import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.storage import storages
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from appointments.models import Appointment
from business.models import BusinessOwnedModel


class Payment(BusinessOwnedModel):
    # Issue #142: pago de una cita (hoy la psicologa lo lleva en Excel).
    # Una cita tiene a lo sumo un pago. Puede existir sin comprobante: el
    # paciente lo sube despues desde su link mientras siga PENDIENTE (#144).

    class Method(models.TextChoices):
        TRANSFERENCIA = 'TRANSFERENCIA', _('Transferencia')
        TARJETA = 'TARJETA', _('Tarjeta')
        EFECTIVO = 'EFECTIVO', _('Efectivo')

    class Timing(models.TextChoices):
        ADELANTADO = 'ADELANTADO', _('Antes de la cita')
        DESPUES = 'DESPUES', _('Despues de la cita')

    class Status(models.TextChoices):
        PENDIENTE = 'PENDIENTE', _('Pendiente')
        PAGADO = 'PAGADO', _('Pagado')

    class Bank(models.TextChoices):
        # Bancos del diseño de la pagina publica (#144). Solo aplica a
        # transferencias; en efectivo o tarjeta queda vacio.
        BI = 'BI', _('Banco Industrial')
        GYT = 'GYT', _('G&T Continental')
        BANRURAL = 'BANRURAL', _('Banrural')
        BAC = 'BAC', _('BAC Credomatic')
        BAM = 'BAM', _('Bam')
        PROMERICA = 'PROMERICA', _('Promerica')

    # PROTECT: un pago es un registro de dinero, no se borra con la cita
    # (las citas tampoco se borran, se desactivan).
    appointment = models.OneToOneField(
        'appointments.Appointment', on_delete=models.PROTECT, related_name='payment')
    method = models.CharField(max_length=20, choices=Method.choices)
    timing = models.CharField(max_length=20, choices=Timing.choices)
    amount = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDIENTE)
    paid_at = models.DateTimeField(null=True, blank=True)
    bank = models.CharField(max_length=20, choices=Bank.choices, blank=True, default='')
    # Numero de referencia de la transferencia (opcional): ayuda a la
    # psicologa a encontrarla en su banco al verificar.
    reference = models.CharField(max_length=50, blank=True, default='')
    # Quien lo registro desde Tulip; vacio si lo reporto el paciente (#144).
    created_by = models.ForeignKey(
        get_user_model(), null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @staticmethod
    def deduce_timing(appointment, paid_day):
        # Pagado (o reportado) antes del dia de la cita = ADELANTADO; ese
        # dia o despues = DESPUES.
        if paid_day < appointment.date:
            return Payment.Timing.ADELANTADO
        return Payment.Timing.DESPUES

    def __str__(self):
        return f'{self.appointment} - Q{self.amount} ({self.status})'


def receipt_upload_to(instance, filename):
    # Nombre aleatorio: no se puede adivinar y no lleva el nombre del
    # paciente ni el nombre original del archivo.
    return f'receipts/{instance.business_id}/{uuid.uuid4().hex}.jpg'


def receipt_storage():
    # Donde se guardan los comprobantes: settings.RECEIPTS_STORAGE. Hoy una
    # carpeta privada en el disco (NO media/, que es publica); al cambiar de
    # hosting se cambia solo ese setting (ej. django-storages con S3/R2).
    return storages.create_storage(settings.RECEIPTS_STORAGE)


class PaymentReceipt(BusinessOwnedModel):
    # Issue #142: comprobante (imagen) de un pago. Un pago puede tener
    # varios: si suben una foto equivocada se sube otra y la anterior queda
    # en el historial. Decision del equipo: NINGUN comprobante se borra (no
    # hay endpoint para borrar y PROTECT impide borrarlo junto al pago).
    # La imagen llega ya revisada y comprimida (payments/receipts.py).
    MAX_PER_PAYMENT = 5  # tope para que nadie llene el disco subiendo fotos

    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name='receipts')
    image = models.ImageField(upload_to=receipt_upload_to, storage=receipt_storage)
    # Quien lo subio desde Tulip; vacio si lo subio el paciente (#144).
    uploaded_by = models.ForeignKey(
        get_user_model(), null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f'Comprobante {self.pk} del pago {self.payment_id}'


class BankAccount(BusinessOwnedModel):
    # Issue #144 (#159): cuentas del negocio que ve el paciente en su link
    # para transferir. Solo el administrador del negocio las maneja. No se
    # borran, se desactivan (como las tarifas del #143).

    class AccountType(models.TextChoices):
        MONETARIA = 'MONETARIA', _('Monetaria')
        AHORRO = 'AHORRO', _('Ahorro')

    bank = models.CharField(max_length=20, choices=Payment.Bank.choices)
    account_type = models.CharField(max_length=20, choices=AccountType.choices)
    number = models.CharField(max_length=30)
    holder = models.CharField(max_length=150)  # titular de la cuenta
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['bank', 'number']
        constraints = [
            # La misma cuenta no se registra dos veces en el negocio.
            models.UniqueConstraint(
                fields=['business', 'bank', 'number'],
                name='unique_bank_account_per_business',
            ),
        ]

    def __str__(self):
        return f'{self.get_bank_display()} {self.number} ({self.holder})'


class AppointmentLink(BusinessOwnedModel):
    # Issue #144 (#157): link que la psicologa manda por WhatsApp para que
    # el paciente, SIN cuenta, confirme su cita y reporte su pago.
    # El token es la llave: aleatorio (secrets, 256 bits), imposible de
    # adivinar y nunca el id de la cita. Se guarda tal cual para poder
    # volver a mostrar el mismo link (el link no da datos clinicos).
    # Queda atado a la cita, al paciente y al negocio: si a la cita le
    # cambian el paciente, el link deja de servir.
    VALID_DAYS_AFTER = 30  # sirve hasta 30 dias despues de la cita

    appointment = models.ForeignKey(
        'appointments.Appointment', on_delete=models.PROTECT, related_name='links')
    patient = models.ForeignKey(
        'patient.Patient', on_delete=models.PROTECT, related_name='+')
    token = models.CharField(max_length=64, unique=True, editable=False)
    # Al regenerar, el link anterior se apaga (no se borra: historial).
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        get_user_model(), null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            # A lo sumo un link activo por cita.
            models.UniqueConstraint(
                fields=['appointment'], condition=models.Q(is_active=True),
                name='one_active_link_per_appointment',
            ),
        ]

    @staticmethod
    def new_token():
        return secrets.token_urlsafe(32)

    @property
    def expires_on(self):
        return self.appointment.date + timedelta(days=self.VALID_DAYS_AFTER)

    def is_usable(self):
        # Todas las razones por las que un link deja de servir. El
        # endpoint publico responde el mismo 404 en cualquier caso, sin
        # decir cual fue (no le da pistas a quien prueba links).
        appointment = self.appointment
        return (
            self.is_active
            and appointment.is_active
            and appointment.status != Appointment.StatusType.CANCELLED
            and appointment.patient_id == self.patient_id
            and appointment.business_id == self.business_id
            and self.business.is_active
            and timezone.localdate() <= self.expires_on
        )

    def __str__(self):
        return f'Link de la cita {self.appointment_id} ({"activo" if self.is_active else "apagado"})'
