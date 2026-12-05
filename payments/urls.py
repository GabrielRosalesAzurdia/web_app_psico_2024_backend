from django.urls import path

from payments.views import BankAccountDetailApiView, BankAccountListCreateApiView

urlpatterns = [
    # Issue #144 (#159): cuentas bancarias del negocio.
    path('bank-accounts/',
         BankAccountListCreateApiView.as_view(), name='bank-account-list'),
    path('bank-accounts/<int:pk>/',
         BankAccountDetailApiView.as_view(), name='bank-account-detail'),
]
