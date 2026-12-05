from datetime import timedelta

from django.db import transaction
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.generics import ListCreateAPIView, RetrieveUpdateDestroyAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.status import HTTP_201_CREATED
from rest_framework.views import APIView

from appointments.models import Appointment
from audit.models import AuditLog
from business.mixins import BusinessScopedMixin
from payments.models import AppointmentLink, BankAccount, Payment, PaymentReceipt
from payments.serializers import (
    AppointmentLinkRequestSerializer,
    AppointmentLinkSerializer,
    BankAccountSerializer,
    PaymentReceiptSerializer,
    PaymentReceiptUploadSerializer,
    PaymentSerializer,
)
from psico_auth.permissions import IsBusinessAdministratorOrReadOnly, staff_permission


class AppointmentPaymentMixin(BusinessScopedMixin):
    # Issue #142: lo comun de las vistas de pago. La cita sale de la URL y
    # se busca solo en el negocio de la cuenta: cita de otro negocio -> 404.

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


class PaymentApiView(AppointmentPaymentMixin, APIView):
    # Issue #142: GET / POST / PATCH /api/v1/appointment/<appointment_id>/payment/
    # Ver el pago: cualquier cuenta del negocio. Registrarlo o cambiarlo:
    # casilla de citas (manage_appointments).
    permission_classes = [IsAuthenticated, staff_permission('manage_appointments', writes_only=True)]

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


class PaymentReceiptListApiView(AppointmentPaymentMixin, APIView):
    # Issue #142: GET / POST /api/v1/appointment/<appointment_id>/payment/receipts/
    # GET: lista de comprobantes del pago (cualquier cuenta del negocio).
    # POST: sube uno nuevo (multipart, campo "image"; casilla de citas).
    # No hay PUT ni DELETE: ningun comprobante se borra ni se reemplaza;
    # si la foto esta mal se sube otra y queda el historial.
    permission_classes = [IsAuthenticated, staff_permission('manage_appointments', writes_only=True)]

    def get(self, request, appointment_id):
        payment = self.get_payment(self.get_appointment())
        return Response(PaymentReceiptSerializer(payment.receipts.all(), many=True).data)

    def post(self, request, appointment_id):
        appointment = self.get_appointment()
        payment = self.get_payment(appointment)
        # Revisa y comprime la imagen (payments/receipts.py).
        serializer = PaymentReceiptUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            # Bloquea el pago para que dos subidas al mismo tiempo no pasen
            # juntas el tope de comprobantes (en Postgres; SQLite lo ignora).
            payment = Payment.objects.select_for_update().get(pk=payment.pk)
            if payment.receipts.count() >= PaymentReceipt.MAX_PER_PAYMENT:
                raise ValidationError({'image': (
                    f'Este pago ya tiene {PaymentReceipt.MAX_PER_PAYMENT} comprobantes, '
                    'que es el maximo.')})
            receipt = PaymentReceipt.objects.create(
                business=self.business, payment=payment,
                image=serializer.validated_data['image'], uploaded_by=request.user)
            self.audit(AuditLog.ActionTypes.CREATE, appointment)
        return Response(PaymentReceiptSerializer(receipt).data, status=HTTP_201_CREATED)


class PaymentReceiptImageApiView(AppointmentPaymentMixin, APIView):
    # Issue #142: GET /api/v1/appointment/<appointment_id>/payment/receipts/<receipt_id>/
    # Devuelve la imagen (JPEG). Solo cuentas del negocio del pago; para
    # cualquier otro, 404. El frontend la pide con axios (responseType
    # 'blob') porque lleva el token: no sirve un <img src> directo.
    permission_classes = [IsAuthenticated]

    def get(self, request, appointment_id, receipt_id):
        payment = self.get_payment(self.get_appointment())
        receipt = get_object_or_404(
            PaymentReceipt, pk=receipt_id, payment=payment, business=self.business)
        try:
            image = receipt.image.open('rb')
        except OSError:
            # El registro existe pero el archivo ya no (ej. el disco de
            # Render se borra en cada deploy). 404 claro en vez de un 500;
            # el registro NO se borra: queda la constancia de que se subio.
            raise NotFound('La imagen de este comprobante ya no está disponible.')
        response = FileResponse(
            image, content_type='image/jpeg', filename=f'comprobante-{receipt.pk}.jpg')
        # Dato privado: que el navegador ni proxies lo guarden en cache.
        response['Cache-Control'] = 'private, no-store'
        return response


class BankAccountListCreateApiView(BusinessScopedMixin, ListCreateAPIView):
    # Issue #144 (#159): GET  /api/v1/payments/bank-accounts/ -> cuentas del negocio
    #                    POST /api/v1/payments/bank-accounts/ -> nueva (solo admin)
    # Por defecto solo las activas (las que ve el paciente en su link);
    # ?includeInactive=true tambien trae las desactivadas (pantalla del admin).
    serializer_class = BankAccountSerializer
    permission_classes = [IsAuthenticated, IsBusinessAdministratorOrReadOnly]
    pagination_class = None

    def get_queryset(self):
        queryset = BankAccount.objects.all()
        if self.request.query_params.get('include_inactive') != 'true':
            queryset = queryset.filter(is_active=True)
        return queryset


class BankAccountDetailApiView(BusinessScopedMixin, RetrieveUpdateDestroyAPIView):
    # Issue #144 (#159): GET / PATCH / DELETE /api/v1/payments/bank-accounts/<pk>/
    # Cuenta de otro negocio -> 404 (lo filtra el mixin). DELETE no borra la
    # fila, solo la desactiva: deja de mostrarse al paciente.
    serializer_class = BankAccountSerializer
    permission_classes = [IsAuthenticated, IsBusinessAdministratorOrReadOnly]
    queryset = BankAccount.objects.all()

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save()


class AppointmentLinkApiView(BusinessScopedMixin, APIView):
    # Issue #144 (#157): POST /api/v1/appointment/<appointment_id>/link/
    # Boton "Generar mensaje" (casilla de citas). Si la cita ya tiene un
    # link que sirve, devuelve EL MISMO (200) para no romper el que el
    # paciente ya tiene en WhatsApp. Con {"regenerate": true}, o si el
    # anterior ya no sirve (ej. cambiaron el paciente), apaga el anterior y
    # crea uno nuevo (201).
    permission_classes = [IsAuthenticated, staff_permission('manage_appointments')]

    def post(self, request, appointment_id):
        options = AppointmentLinkRequestSerializer(data=request.data)
        options.is_valid(raise_exception=True)

        with transaction.atomic():
            # Bloquea la cita: dos clics a la vez no crean dos links.
            appointment = self.get_business_object(
                Appointment.objects.select_for_update(), pk=appointment_id)
            if not appointment.is_active or appointment.status == Appointment.StatusType.CANCELLED:
                raise ValidationError({'appointment': (
                    'La cita esta cancelada o desactivada: no se puede generar un link.')})
            last_day = appointment.date + timedelta(days=AppointmentLink.VALID_DAYS_AFTER)
            if timezone.localdate() > last_day:
                raise ValidationError({'appointment': (
                    f'La cita paso hace mas de {AppointmentLink.VALID_DAYS_AFTER} dias: '
                    'ya no se puede generar un link.')})

            current = appointment.links.filter(is_active=True).first()
            if current and current.is_usable() and not options.validated_data['regenerate']:
                return Response(AppointmentLinkSerializer(current).data)

            appointment.links.filter(is_active=True).update(is_active=False)
            link = AppointmentLink.objects.create(
                business=self.business, appointment=appointment,
                patient=appointment.patient, token=AppointmentLink.new_token(),
                created_by=request.user)
        return Response(AppointmentLinkSerializer(link).data, status=HTTP_201_CREATED)
