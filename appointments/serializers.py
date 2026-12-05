from rest_framework import serializers
from django.utils.timezone import localdate
from appointments.models import Appointment, SessionType
from appointments.schedule import ScheduleError, resolve_hour
from business.permissions import get_user_business
from business.serializers import BusinessScopedSerializerMixin
from patient.serializers import PatientSerializer

from psico_auth.serializer import UserSerializer



class DoctorSerializer(serializers.Serializer):
    # Salida del endpoint GET /api/v1/appointment/doctors/.
    #
    # Serializa instancias de User (no hay modelo Psicologo: el campo
    # Appointment.doctor apunta directo a User). Se expone solo lo que
    # el formulario de citas necesita para pintar y enviar el <select>:
    #   - id        -> value de cada <option> (lo que se manda al crear la cita)
    #   - full_name -> texto visible de la opcion
    # username / first_name / last_name / email van incluidos por si el
    # front quiere mostrarlos, pero no son imprescindibles.
    id = serializers.IntegerField()
    username = serializers.CharField()
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    email = serializers.EmailField()
    full_name = serializers.SerializerMethodField()

    def get_full_name(self, obj):
        # User.get_full_name() = "first_name last_name" ya recortado.
        # Si el usuario no tiene nombre cargado, cae al username para no
        # devolver una opcion con texto vacio.
        return obj.get_full_name() or obj.username


class SessionTypeSerializer(serializers.ModelSerializer):
    # Issue #143: tipo de sesion con su precio. El negocio lo pone la vista.

    class Meta:
        model = SessionType
        fields = ['id', 'name', 'price', 'is_active', 'created_at']
        read_only_fields = ['created_at']

    def validate_name(self, value):
        # Mismo criterio que el nombre del paciente: unico en el negocio,
        # sin distinguir mayus/minus, incluidos los desactivados. Da un 400
        # claro; el UniqueConstraint del modelo es el respaldo.
        value = value.strip()
        business = get_user_business(self.context['request'].user)
        qs = SessionType.objects.filter(business=business, name__iexact=value)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(
                'Ya existe un tipo de sesion con este nombre.')
        return value


class AppointmentSerializer(BusinessScopedSerializerMixin, serializers.ModelSerializer):
    # Multi-tenant: paciente y psicologo solo del negocio de la cuenta.
    business_scoped_fields = {
        'patient': 'business',
        'doctor': 'profile__business',
        'session_type': 'business',
    }

    # created_by = serializers.HiddenField(
    #     default=serializers.CurrentUserDefault()
    # )

    #goal = GoalSerializer(required=False)


    # Opcional: si mandan `time_block`, la hora se deriva del bloque.
    # allow_null=True: AppointmentCreateApiView.post() arma el dict con
    # request.data.get('hour') (None explicito cuando no se manda, no
    # ausente), asi que sin allow_null el campo rechazaba "None" antes de
    # que validate()/resolve_hour() llegara a derivarla del bloque.
    hour = serializers.TimeField(required=False, allow_null=True)

    class Meta:
        model = Appointment
        fields = '__all__'
        # confirmed_at lo marca el paciente desde su link (#144) y price lo
        # copia el servidor de la tarifa (#143): el frontend no los manda.
        read_only_fields = ['confirmed_at', 'price']

    def _current(self, data, field):
        if field in data:
            return data[field]
        return getattr(self.instance, field, None)

    def validate(self, data):
        status = data.get('status')
        date = data.get('date')

        if self.instance:
            status = status or self.instance.status
            date = date or self.instance.date
        # localdate() (no now().date()): ver appointments/views.py.
        if date > localdate() and status == 'DONE':
            raise serializers.ValidationError({"status": "No se puede marcar como cumplida una cita futura"})

        # --- Validacion de horario (bloque de 40min u hora libre) ---
        time_block = self._current(data, 'time_block')
        hour = self._current(data, 'hour')
        try:
            data['hour'] = resolve_hour(time_block, hour)
        except ScheduleError as exc:
            raise serializers.ValidationError({exc.field: exc.message})

        # Doble reserva: el mismo psicologo no puede tener dos citas
        # vigentes a la misma fecha y hora.
        doctor = self._current(data, 'doctor')
        if doctor and date:
            clash = Appointment.objects.filter(
                doctor=doctor, date=date, hour=data['hour'], is_active=True
            ).exclude(status=Appointment.StatusType.CANCELLED)
            if self.instance:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise serializers.ValidationError(
                    {"hour": "El psicologo ya tiene una cita en ese horario."}
                )

        # Issue #143: al elegir (o cambiar) el tipo de sesion, la cita copia
        # el precio vigente en ese momento. Si en una edicion no se toca el
        # tipo, el precio guardado se queda igual aunque la tarifa ya cambio.
        if 'session_type' in data:
            session_type = data['session_type']
            changed = self.instance is None or session_type != self.instance.session_type
            if changed:
                if session_type is not None and not session_type.is_active:
                    raise serializers.ValidationError(
                        {"session_type": "Este tipo de sesion esta desactivado."})
                data['price'] = session_type.price if session_type else None

        # Issue #145: si se cambia la fecha o la hora, la confirmacion del
        # paciente era para el horario anterior: se borra para que vuelva
        # a confirmar.
        if self.instance and self.instance.confirmed_at and (
                date != self.instance.date or data['hour'] != self.instance.hour):
            data['confirmed_at'] = None
        return data
class AppointmentReadSerializer(AppointmentSerializer):
    patient = PatientSerializer()
    doctor = UserSerializer()
    attendance_status = serializers.SerializerMethodField()
    # Issue #142: PENDIENTE / PAGADO, o null si la cita no tiene pago.
    payment_status = serializers.SerializerMethodField()

    def get_payment_status(self, obj):
        # Sin pago, obj.payment lanza un error que hereda de AttributeError,
        # asi que getattr con default devuelve None.
        payment = getattr(obj, 'payment', None)
        return payment.status if payment else None

    def get_attendance_status(self, obj):
        mapping = {
            'PENDING':   'PENDIENTE',
            'DONE':      'CUMPLIDA',
            'CANCELLED': 'NO CUMPLIDA',
        }
        return mapping.get(obj.status, obj.status)

