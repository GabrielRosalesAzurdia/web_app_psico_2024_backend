from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.status import HTTP_201_CREATED
from rest_framework.views import APIView

from appointments.models import Appointment
from audit.models import AuditLog
from business.mixins import BusinessScopedMixin
from payments.models import Payment
from payments.serializers import PaymentSerializer
from psico_auth.permissions import staff_permission


class PaymentApiView(BusinessScopedMixin, APIView):
    # Issue #142: GET / POST / PATCH /api/v1/appointment/<appointment_id>/payment/
    # Ver el pago: cualquier cuenta del negocio. Registrarlo o cambiarlo:
    # casilla de citas (manage_appointments). Cita de otro negocio -> 404.
    permission_classes = [IsAuthenticated, staff_permission('manage_appointments', writes_only=True)]

    def get_appointment(self):
        return self.get_business_object(Appointment, pk=self.kwargs['appointment_id'])

    def get_payment(self, appointment):
        try:
            return appointment.payment
        except Payment.DoesNotExist:
            raise NotFound('Esta cita no tiene un pago registrado.')

    def audit(self, action, appointment):
        # RNF-03: cada cambio de pago queda en la bitacora del paciente.
        # (AuditLogMixin no sirve aqui: la URL lleva la cita, no el paciente.)
        AuditLog.objects.create(
            business=self.business, user=self.request.user,
            action=action, patient=appointment.patient)

    def get(self, request, appointment_id):
        payment = self.get_payment(self.get_appointment())
        return Response(PaymentSerializer(payment).data)

    def post(self, request, appointment_id):
        appointment = self.get_appointment()
        if Payment.objects.filter(appointment=appointment).exists():
            raise ValidationError({'appointment': 'Esta cita ya tiene un pago: editalo.'})
        serializer = PaymentSerializer(data=request.data, context={'appointment': appointment})
        serializer.is_valid(raise_exception=True)
        payment = serializer.save(
            business=self.business, appointment=appointment, created_by=request.user)
        self.audit(AuditLog.ActionTypes.CREATE, appointment)
        return Response(PaymentSerializer(payment).data, status=HTTP_201_CREATED)

    def patch(self, request, appointment_id):
        appointment = self.get_appointment()
        payment = self.get_payment(appointment)
        serializer = PaymentSerializer(
            payment, data=request.data, partial=True, context={'appointment': appointment})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        self.audit(AuditLog.ActionTypes.UPDATE, appointment)
        return Response(serializer.data)
