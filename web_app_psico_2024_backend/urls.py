"""
URL configuration for web_app_psico_2024_backend project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from appointments.views import DashboardTodayApiView,DashboardMonthlyProgressApiView
from payments.public_views import PublicPaymentLinkApiView

from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path('admin/', admin.site.urls),

    path('api/v1/profile/', include('profiles.urls')),
    path('api/v1/auth/', include('psico_auth.urls')),
    path('api/v1/patient/', include('patient.urls')),
    path('api/v1/appointment/', include('appointments.urls')),
    path('api/v1/express-appointment/', include('express_appointment.urls')),
    path('api/v1/dashboard/today/', DashboardTodayApiView.as_view(), name='dashboard-today'),
    path('api/v1/dashboard/monthly-progress/', DashboardMonthlyProgressApiView.as_view(), name='dashboard-monthly'),
    path('api/v1/activity/', include('activity.urls')),
    path('api/v1/note/', include('note.urls')),
    path('api/v1/reports/', include('reports.urls')),
    path('api/v1/audit/', include('audit.urls')),
    path('api/v1/notifications/', include('notifications.urls')),
    path('api/v1/payments/', include('payments.urls')),
    # Issue #144: pagina publica del paciente (SIN login, con limite de intentos).
    path('api/v1/public/pay/<str:token>/', PublicPaymentLinkApiView.as_view(), name='public-pay'),
    path('api/v1/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/v1/docs/',
         SpectacularSwaggerView.as_view(url_name='schema'),
         name='swagger-ui'),
]

urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
urlpatterns += staticfiles_urlpatterns()