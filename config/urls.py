from django.conf import settings
from django.urls import include, path
from django.views.generic import TemplateView
from rest_framework.routers import DefaultRouter

from accounts import views as accounts
from consultations.views import SessionViewSet
from wallet import views as wallet

router = DefaultRouter(trailing_slash=True)
router.register("sessions", SessionViewSet, basename="session")

demo_config = {
    "billingMinuteSeconds": settings.BILLING_MINUTE_SECONDS,
    "minStartMinutes": settings.MIN_START_MINUTES,
    # The demo page plays the payment gateway, so it needs the dev secret. Never sent outside DEBUG.
    "webhookSecret": settings.RECHARGE_WEBHOOK_SECRET if settings.DEBUG else "",
}

urlpatterns = [
    path("", TemplateView.as_view(template_name="index.html", extra_context={"demo_config": demo_config})),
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
