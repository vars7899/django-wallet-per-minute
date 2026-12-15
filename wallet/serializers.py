from decimal import Decimal

from rest_framework import serializers

from .models import Recharge, Wallet, WalletTransaction


class WalletSerializer(serializers.ModelSerializer):
    class Meta:
        model = Wallet
        fields = ["balance"]


class RechargeSerializer(serializers.ModelSerializer):
    amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("1"), max_value=Decimal("100000")
    )

    class Meta:
        model = Recharge
        fields = ["id", "reference", "amount", "status", "created_at", "completed_at", "callback_count"]
        read_only_fields = ["reference", "status", "created_at", "completed_at", "callback_count"]


class WalletTransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = WalletTransaction
        fields = ["id", "kind", "amount", "balance_after", "reference", "created_at"]


class RechargeCallbackSerializer(serializers.Serializer):
    reference = serializers.CharField(max_length=40)
    status = serializers.ChoiceField(choices=[Recharge.Status.SUCCESS, Recharge.Status.FAILED])
