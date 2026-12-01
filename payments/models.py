from django.contrib.auth import get_user_model
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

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
    # Quien lo registro desde Tulip; vacio si lo reporto el paciente (#144).
    created_by = models.ForeignKey(
        get_user_model(), null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.appointment} - Q{self.amount} ({self.status})'
