import re
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework import serializers

from business.permissions import get_user_business
from payments.models import AppointmentLink, BankAccount, Payment, PaymentReceipt
from payments.receipts import compress_receipt



def validate_receipt_image(value):
    # Revisa y comprime el comprobante (payments/receipts.py); si no sirve,
    # da un 400 con el motivo. Lo usan el personal y el link del paciente.
    try:
        return compress_receipt(value)
    except DjangoValidationError as error:
        raise serializers.ValidationError(error.messages)


class PaymentSerializer(serializers.ModelSerializer):
    # Issue #142. La cita sale de la URL (la vista la pasa en el context como
    # 'appointment'), nunca del body: asi no se puede colgar un pago a una
    # cita de otro negocio.
    amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=0, required=False)
    timing = serializers.ChoiceField(choices=Payment.Timing.choices, required=False)
    # Cuantos comprobantes tiene (la lista esta en .../payment/receipts/).
    receipts_count = serializers.IntegerField(source='receipts.count', read_only=True)

    class Meta:
        model = Payment
        fields = ['id', 'appointment', 'method', 'timing', 'amount', 'status',
                  'paid_at', 'bank', 'reference', 'created_by', 'created_at',
                  'updated_at', 'receipts_count']
        read_only_fields = ['appointment', 'created_by', 'created_at', 'updated_at']

    def _current(self, data, field):
        if field in data:
            return data[field]
        return getattr(self.instance, field, None)

    def validate(self, data):
        appointment = self.context['appointment']

        # Monto: si no lo mandan al crear, el precio que la cita copio de su
        # tarifa (#143). Una cita sin tipo de sesion no tiene precio.
        if self.instance is None and 'amount' not in data:
            if appointment.price is None:
                raise serializers.ValidationError(
                    {'amount': 'La cita no tiene precio: indica el monto.'})
            data['amount'] = appointment.price

        # Banco y referencia solo en transferencias.
        if self._current(data, 'method') != Payment.Method.TRANSFERENCIA:
            data['bank'] = ''
            data['reference'] = ''

        # Fecha de pago: al pasar a PAGADO, ahora (si no la mandan); al
        # volver a PENDIENTE se borra.
        status = self._current(data, 'status') or Payment.Status.PENDIENTE
        if status == Payment.Status.PAGADO:
            if not self._current(data, 'paid_at'):
                data['paid_at'] = timezone.now()
        else:
            data['paid_at'] = None

        # Momento: si no lo mandan al crear, se deduce. Pagado (o reportado)
        # antes del dia de la cita = ADELANTADO; ese dia o despues = DESPUES.
        if self.instance is None and 'timing' not in data:
            paid_day = timezone.localdate(data['paid_at']) if data['paid_at'] else timezone.localdate()
            data['timing'] = Payment.deduce_timing(appointment, paid_day)
        return data


class PaymentReceiptSerializer(serializers.ModelSerializer):
    # Issue #142: datos del comprobante, SIN la ruta del archivo. La imagen
    # solo se ve por el endpoint con login (.../receipts/<id>/).
    class Meta:
        model = PaymentReceipt
        fields = ['id', 'payment', 'uploaded_by', 'created_at']
        read_only_fields = fields


class PaymentReceiptUploadSerializer(serializers.Serializer):
    # Issue #142: subida del comprobante (multipart, campo "image").
    # FileField y no ImageField: la revision la hace compress_receipt.
    image = serializers.FileField()

    def validate_image(self, value):
        return validate_receipt_image(value)


class BankAccountSerializer(serializers.ModelSerializer):
    # Issue #144 (#159): cuenta bancaria del negocio. El negocio lo pone la
    # vista, nunca el body.
    class Meta:
        model = BankAccount
        fields = ['id', 'bank', 'account_type', 'number', 'holder', 'is_active', 'created_at']
        read_only_fields = ['created_at']

    def validate_number(self, value):
        value = value.strip()
        if not re.fullmatch(r'[0-9][0-9 -]{2,28}[0-9]', value):
            raise serializers.ValidationError(
                'Escribe solo numeros (pueden ir separados por guiones o espacios).')
        return value

    def validate_holder(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('Escribe el nombre del titular.')
        return value

    def validate(self, data):
        # Misma cuenta dos veces en el negocio -> 400 claro (el
        # UniqueConstraint del modelo es el respaldo).
        bank = data.get('bank', getattr(self.instance, 'bank', None))
        number = data.get('number', getattr(self.instance, 'number', None))
        business = get_user_business(self.context['request'].user)
        qs = BankAccount.objects.filter(business=business, bank=bank, number=number)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError({'number': 'Esta cuenta ya esta registrada.'})
        return data


class AppointmentLinkSerializer(serializers.ModelSerializer):
    # Issue #144 (#157): lo que recibe el boton "Generar mensaje". El
    # frontend arma la URL de la pagina publica con el token.
    expires_on = serializers.DateField(read_only=True)

    class Meta:
        model = AppointmentLink
        fields = ['token', 'expires_on', 'created_at']
        read_only_fields = fields


class AppointmentLinkRequestSerializer(serializers.Serializer):
    # regenerate=true apaga el link anterior y crea uno nuevo.
    regenerate = serializers.BooleanField(default=False)


class PublicBankAccountSerializer(serializers.ModelSerializer):
    # Issue #144 (#158): cuenta tal como la ve el paciente (sin id ni nada
    # interno).
    bank_name = serializers.CharField(source='get_bank_display')
    account_type_name = serializers.CharField(source='get_account_type_display')

    class Meta:
        model = BankAccount
        fields = ['bank', 'bank_name', 'account_type', 'account_type_name', 'number', 'holder']


class PublicPaymentReportSerializer(serializers.Serializer):
    # Issue #144 (#158): lo que manda el paciente desde su link. Solo
    # efectivo o transferencia (tarjeta no, por ahora). La vista pasa el
    # negocio del link en el context como 'business'.
    method = serializers.ChoiceField(choices=[
        (Payment.Method.EFECTIVO, Payment.Method.EFECTIVO.label),
        (Payment.Method.TRANSFERENCIA, Payment.Method.TRANSFERENCIA.label),
    ])
    amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal('0.01'), required=False)
    bank = serializers.ChoiceField(choices=Payment.Bank.choices, required=False, allow_blank=True)
    reference = serializers.CharField(max_length=50, required=False, allow_blank=True)
    image = serializers.FileField(required=False)

    def validate_image(self, value):
        return validate_receipt_image(value)

    def validate(self, data):
        errors = {}
        if data['method'] == Payment.Method.TRANSFERENCIA:
            bank = data.get('bank')
            if not bank:
                errors['bank'] = 'Elige el banco al que transferiste.'
            elif not BankAccount.objects.filter(
                    business=self.context['business'], bank=bank, is_active=True).exists():
                errors['bank'] = 'La clinica no tiene cuenta en ese banco.'
            if not data.get('image'):
                errors['image'] = 'Sube la foto del comprobante de la transferencia.'
            data['reference'] = data.get('reference', '').strip()
        else:
            if data.get('image'):
                errors['image'] = 'El comprobante solo se sube en transferencias.'
            data['bank'] = ''
            data['reference'] = ''
        if errors:
            raise serializers.ValidationError(errors)
        return data
