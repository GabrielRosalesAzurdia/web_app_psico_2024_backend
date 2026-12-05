from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from appointments.models import Appointment
from audit.models import AuditLog
from notifications.models import Notification
from payments.models import AppointmentLink, BankAccount, Payment, PaymentReceipt
from payments.serializers import PublicBankAccountSerializer, PublicPaymentReportSerializer
from payments.throttles import (
    PublicLinkSendPerLinkThrottle,
    PublicLinkSendThrottle,
    PublicLinkViewThrottle,
    PublicThrottled,
)

# Issue #144 (#158): LA UNICA PUERTA SIN LOGIN DE TULIP.
# Reglas de este archivo:
#  - No hay cuenta: el negocio, la cita y el paciente salen SOLO del link
#    (token), nunca de lo que mande el navegador.
#  - Lo que se devuelve es una lista cerrada (public_link_data): nada
#    clinico (notas, diagnostico, expediente) ni nombres del paciente o
#    del psicologo. Si alguien agrega un campo a la cita, no se cuela aqui.
#  - Cualquier link que no sirva da el MISMO 404, sin decir por que.

LINK_NOT_FOUND = 'Link no encontrado.'


def public_link_data(link):
    appointment = link.appointment
    payment = Payment.objects.filter(appointment=appointment).first()
    accounts = BankAccount.objects.filter(business=link.business, is_active=True)
    return {
        'business_name': link.business.name,
        'date': appointment.date,
        'hour': appointment.hour,
        'place': appointment.get_place_display(),
        'suggested_amount': payment.amount if payment else appointment.price,
        'payment_status': payment.status if payment else None,
        'confirmed': appointment.confirmed_at is not None,
        # Ya verificado (PAGADO) -> la pagina solo muestra, no deja enviar.
        'can_send': payment is None or payment.status == Payment.Status.PENDIENTE,
        'expires_on': link.expires_on,
        'bank_accounts': PublicBankAccountSerializer(accounts, many=True).data,
    }


class PublicPaymentLinkApiView(APIView):
    # GET  /api/v1/public/pay/<token>/ -> datos de la cita para el paciente
    # POST /api/v1/public/pay/<token>/ -> confirma la cita y reporta el pago
    #   (multipart: method, amount?, bank?, reference?, image?)
    authentication_classes = []  # no lee tokens de sesion: es publica
    permission_classes = [AllowAny]
    throttle_classes = [
        PublicLinkViewThrottle, PublicLinkSendThrottle, PublicLinkSendPerLinkThrottle]

    def throttled(self, request, wait):
        raise PublicThrottled(wait)

    def get_link(self, token):
        link = (AppointmentLink.objects
                .select_related('appointment', 'business')
                .filter(token=token).first())
        if link is None or not link.is_usable():
            raise NotFound(LINK_NOT_FOUND)
        return link

    def get(self, request, token):
        return Response(public_link_data(self.get_link(token)))

    def post(self, request, token):
        link = self.get_link(token)
        serializer = PublicPaymentReportSerializer(
            data=request.data, context={'business': link.business})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        image = data.get('image')

        with transaction.atomic():
            # Bloquea la cita: dos envios a la vez no crean dos pagos.
            appointment = Appointment.objects.select_for_update().get(pk=link.appointment_id)
            payment = Payment.objects.filter(appointment=appointment).first()

            if payment and payment.status == Payment.Status.PAGADO:
                raise ValidationError({'detail': 'Este pago ya fue verificado por la clinica.'})
            if image and payment and payment.receipts.count() >= PaymentReceipt.MAX_PER_PAYMENT:
                raise ValidationError({'image': (
                    'Ya se enviaron varios comprobantes para esta cita. '
                    'Comunicate con la clinica.')})
            amount = data.get('amount') or (payment.amount if payment else appointment.price)
            if amount is None:
                raise ValidationError({'amount': 'Indica cuanto vas a pagar.'})

            fields = {'method': data['method'], 'bank': data['bank'],
                      'reference': data['reference'], 'amount': amount}
            # Como estaba antes, para saber si el efectivo es algo nuevo.
            before = (payment.method, payment.amount) if payment else None
            if payment is None:
                # created_by vacio = lo reporto el paciente. Queda PENDIENTE
                # hasta que la psicologa lo verifique.
                payment = Payment.objects.create(
                    business=link.business, appointment=appointment, created_by=None,
                    timing=Payment.deduce_timing(appointment, timezone.localdate()),
                    **fields)
                action = AuditLog.ActionTypes.CREATE
            else:
                for name, value in fields.items():
                    setattr(payment, name, value)
                payment.save()
                action = AuditLog.ActionTypes.UPDATE
            # RNF-03: user vacio = "Paciente (link)".
            AuditLog.objects.create(
                business=link.business, user=None, action=action, patient=appointment.patient)

            if image:
                PaymentReceipt.objects.create(
                    business=link.business, payment=payment, image=image, uploaded_by=None)
                Notification.for_appointment(appointment, Notification.Kind.PAYMENT_RECEIVED)
            elif (payment.method == Payment.Method.EFECTIVO
                  and before != (Payment.Method.EFECTIVO, payment.amount)):
                # Efectivo no trae foto: se avisa si el pago es nuevo o
                # cambio (antes era transferencia, o cambio el monto).
                # Reenviar lo mismo no crea otro aviso.
                Notification.for_appointment(
                    appointment, Notification.Kind.PAYMENT_REPORTED, amount=payment.amount)

            # Confirmar la cita (#145): campo aparte, NO cambia status.
            if appointment.confirmed_at is None:
                appointment.confirmed_at = timezone.now()
                appointment.save(update_fields=['confirmed_at', 'updated_at'])
                Notification.for_appointment(appointment, Notification.Kind.APPOINTMENT_CONFIRMED)

        link.appointment = appointment
        return Response(public_link_data(link))
