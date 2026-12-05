from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework import serializers

from payments.models import Payment, PaymentReceipt
from payments.receipts import compress_receipt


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
                  'paid_at', 'bank', 'created_by', 'created_at', 'updated_at',
                  'receipts_count']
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

        # Banco solo en transferencias.
        if self._current(data, 'method') != Payment.Method.TRANSFERENCIA:
            data['bank'] = ''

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
            data['timing'] = (Payment.Timing.ADELANTADO if paid_day < appointment.date
                              else Payment.Timing.DESPUES)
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
        try:
            return compress_receipt(value)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.messages)
