from django.urls import path

from appointments.views import (
    AppointmentCreateApiView,
    AppointmentRetrieveApiView,
    AppointmentGetPendingApiView,
    AppointmentTodayApiView,
    DashboardTodayApiView,
    DoctorListApiView,
    AppointmentRemindersApiView,
    SessionTypeListCreateApiView,
    SessionTypeDetailApiView,
)
from payments.views import (
    AppointmentLinkApiView,
    PaymentApiView,
    PaymentReceiptImageApiView,
    PaymentReceiptListApiView,
)

urlpatterns = [
    path('',
         AppointmentCreateApiView.as_view(),
         name='appointment-create'),
    # Va ANTES de '<int:pk>/' para que Django no intente matchear
    # "doctors" como un id de cita. Lista los psicologos asignables
    # en el formulario de citas (campo doctor).
    path('doctors/',
         DoctorListApiView.as_view(),
         name='appointment-doctors'),
    # Issue #143: tarifas por tipo de sesion del negocio.
    path('session-types/',
         SessionTypeListCreateApiView.as_view(),
         name='session-type-list'),
    path('session-types/<int:pk>/',
         SessionTypeDetailApiView.as_view(),
         name='session-type-detail'),
    path('pending/',
         AppointmentGetPendingApiView.as_view(),
         name='appointment-pending'),
    path('reminders/',
         AppointmentRemindersApiView.as_view(),
         name='appointment-reminders'),
    path('<int:pk>/',
         AppointmentRetrieveApiView.as_view(), name='appointment-detail'),
    # Issue #142: pago de la cita.
    path('<int:appointment_id>/payment/',
         PaymentApiView.as_view(), name='appointment-payment'),
    path('<int:appointment_id>/payment/receipts/',
         PaymentReceiptListApiView.as_view(), name='appointment-payment-receipts'),
    path('<int:appointment_id>/payment/receipts/<int:receipt_id>/',
         PaymentReceiptImageApiView.as_view(), name='appointment-payment-receipt-image'),
    # Issue #144: link para el paciente (boton "Generar mensaje").
    path('<int:appointment_id>/link/',
         AppointmentLinkApiView.as_view(), name='appointment-link'),
    path('today/',
         AppointmentTodayApiView.as_view(),
         name='appointment-today'),
    path('dashboard/today/',
         DashboardTodayApiView.as_view(),
         name='dashboard-today'),
]
