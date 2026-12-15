from django.urls import include, path
from rest_framework.routers import DefaultRouter

from accounts import views as accounts
from consultations.views import SessionViewSet
from wallet import views as wallet

router = DefaultRouter(trailing_slash=True)
router.register("sessions", SessionViewSet, basename="session")

urlpatterns = [
    path("api/auth/register/", accounts.register),
    path("api/auth/login/", accounts.login),
    path("api/auth/me/", accounts.me),
    path("api/providers/", accounts.ProviderList.as_view()),
    path("api/wallet/", wallet.wallet),
    path("api/wallet/recharges/", wallet.RechargeListCreate.as_view()),
    path("api/wallet/transactions/", wallet.TransactionList.as_view()),
    path("api/wallet/recharges/callback/", wallet.recharge_callback),
    path("api/", include(router.urls)),
]
