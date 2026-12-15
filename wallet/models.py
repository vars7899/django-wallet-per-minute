import secrets

from django.conf import settings
from django.db import models
from django.db.models import Q


class Wallet(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="wallet")
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    class Meta:
        constraints = [
            # Last line of defence: the database itself refuses a negative balance.
            models.CheckConstraint(name="wallet_balance_non_negative", condition=Q(balance__gte=0)),
        ]

    def __str__(self):
        return f"{self.user} {self.balance}"


def new_reference():
    return "rch_" + secrets.token_hex(8)


class Recharge(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        SUCCESS = "success"
        FAILED = "failed"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recharges")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reference = models.CharField(max_length=40, unique=True, default=new_reference)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    callback_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [models.CheckConstraint(name="recharge_amount_positive", condition=Q(amount__gt=0))]


class WalletTransaction(models.Model):
    """Append-only ledger: one row per balance change, written in the same DB transaction.

    A wallet's balance always equals the sum of its rows' amounts. `reference` is unique,
    so the ledger itself refuses to credit a recharge twice or charge a minute twice.
    """

    class Kind(models.TextChoices):
        RECHARGE = "recharge", "Recharge"
        SESSION_CHARGE = "session_charge", "Session charge"

    wallet = models.ForeignKey(Wallet, on_delete=models.PROTECT, related_name="transactions")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)  # + credit, - debit
    balance_after = models.DecimalField(max_digits=12, decimal_places=2)
    reference = models.CharField(max_length=64, unique=True)  # rch_… or session-<id>-minute-<n>
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["wallet", "-created_at"], name="wallet_tx_by_wallet_time")]
        constraints = [
            models.CheckConstraint(
                name="wallet_tx_sign_matches_kind",
                condition=Q(kind="recharge", amount__gt=0) | Q(kind="session_charge", amount__lt=0),
            ),
            models.CheckConstraint(name="wallet_tx_balance_after_non_negative", condition=Q(balance_after__gte=0)),
        ]
