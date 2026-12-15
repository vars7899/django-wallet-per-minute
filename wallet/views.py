import hmac

from django.conf import settings
from rest_framework import generics, status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from . import services
from .models import WalletTransaction
from .serializers import RechargeCallbackSerializer, RechargeSerializer, WalletSerializer, WalletTransactionSerializer


@api_view(["GET"])
def wallet(request):
    return Response(WalletSerializer(services.wallet_for(request.user)).data)


class RechargeListCreate(generics.ListCreateAPIView):
    """GET: my recharges. POST {amount}: start a recharge; it stays `pending` until the gateway calls back."""

    serializer_class = RechargeSerializer

    def get_queryset(self):
        return self.request.user.recharges.all()

    def perform_create(self, serializer):
        serializer.instance = services.initiate_recharge(self.request.user, serializer.validated_data["amount"])


class TransactionList(generics.ListAPIView):
    """GET: my wallet's ledger, newest first. The balance always equals the sum of these amounts."""

    serializer_class = WalletTransactionSerializer

    def get_queryset(self):
        return WalletTransaction.objects.filter(wallet__user=self.request.user)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def recharge_callback(request):
    """Mock payment-gateway webhook. Authenticated by the X-Webhook-Secret header, not a user token."""
    secret = request.headers.get("X-Webhook-Secret", "")
    if not hmac.compare_digest(secret.encode(), settings.RECHARGE_WEBHOOK_SECRET.encode()):
        raise PermissionDenied("Bad webhook secret.")
    s = RechargeCallbackSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    recharge, credited = services.handle_recharge_callback(**s.validated_data)
    return Response({**RechargeSerializer(recharge).data, "credited": credited}, status=status.HTTP_200_OK)
