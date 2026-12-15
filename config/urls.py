from django.urls import path

from accounts import views as accounts
from wallet import views as wallet

urlpatterns = [
    path("api/auth/register/", accounts.register),
    path("api/auth/login/", accounts.login),
    path("api/auth/me/", accounts.me),
    path("api/providers/", accounts.ProviderList.as_view()),
    path("api/wallet/", wallet.wallet),
    path("api/wallet/recharges/", wallet.RechargeListCreate.as_view()),
    path("api/wallet/recharges/callback/", wallet.recharge_callback),
]
