from django.db import transaction
from django.db.models import F
from django.db.models.functions import Round
from django.utils import timezone
from rest_framework.exceptions import NotFound

from config.errors import BusinessRuleError

from .models import Recharge, Wallet, WalletTransaction


def wallet_for(user):
    return Wallet.objects.get_or_create(user=user)[0]


def _balance_plus(amount):
    # SQLite does decimal maths in floats. Without the rounding, 6.00 - 4 x 1.20 ends up just under 1.20.
    return Round(F("balance") + amount, 2)


def _record(user_id, amount, kind, reference):
    # Our UPDATE holds the wallet row lock until commit, so this read is the balance we just wrote.
    wallet = Wallet.objects.get(user_id=user_id)
    return WalletTransaction.objects.create(
        wallet=wallet, kind=kind, amount=amount, balance_after=wallet.balance, reference=reference
    )


@transaction.atomic
def debit(user_id, amount, reference, kind=WalletTransaction.Kind.SESSION_CHARGE):
    """Take `amount` from the wallet only if the balance covers it. Returns the ledger row, or None.

    The check and the subtraction are one conditional UPDATE (`... SET balance = balance - x
    WHERE balance >= x`), so two concurrent debits can't both pass the check, and the balance
    can't go negative on any database.
    """
    if not Wallet.objects.filter(user_id=user_id, balance__gte=amount).update(balance=_balance_plus(-amount)):
        return None
    return _record(user_id, -amount, kind, reference)


@transaction.atomic
def credit(user_id, amount, reference, kind=WalletTransaction.Kind.RECHARGE):
    Wallet.objects.get_or_create(user_id=user_id)
    Wallet.objects.filter(user_id=user_id).update(balance=_balance_plus(amount))
    return _record(user_id, amount, kind, reference)


def initiate_recharge(user, amount):
    wallet_for(user)
    return Recharge.objects.create(user=user, amount=amount)


@transaction.atomic
def handle_recharge_callback(reference, status):
    """Apply a payment-gateway callback. Safe to receive the same callback any number of times.

    Returns (recharge, credited). Only the first callback can move a recharge out of
    `pending`: the UPDATE below is a compare-and-set on status, so a repeated or
    concurrent "success" finds nothing to update and the wallet is credited once.
    """
    try:
        recharge = Recharge.objects.get(reference=reference)
    except Recharge.DoesNotExist:
        raise NotFound(f"No recharge with reference {reference}.") from None

    Recharge.objects.filter(pk=recharge.pk).update(callback_count=F("callback_count") + 1)
    moved = Recharge.objects.filter(pk=recharge.pk, status=Recharge.Status.PENDING).update(
        status=status, completed_at=timezone.now()
    )
    if moved and status == Recharge.Status.SUCCESS:
        credit(recharge.user_id, recharge.amount, reference=recharge.reference)

    recharge.refresh_from_db()
    if not moved and recharge.status != status:
        raise BusinessRuleError(
            "recharge_already_final",
            f"Recharge {reference} is already '{recharge.status}' and can't change to '{status}'.",
        )
    return recharge, bool(moved and status == Recharge.Status.SUCCESS)
