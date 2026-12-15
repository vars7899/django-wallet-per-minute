from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import NotFound

from config.errors import BusinessRuleError

from .models import Recharge, Wallet


def wallet_for(user):
    return Wallet.objects.get_or_create(user=user)[0]


def debit(user_id, amount):
    """Take `amount` from the wallet only if the balance covers it. Returns True if it did.

    This is one conditional UPDATE (`... SET balance = balance - x WHERE balance >= x`),
    so two concurrent debits can't both pass the check, and the balance can't go
    negative on any database.
    """
    return Wallet.objects.filter(user_id=user_id, balance__gte=amount).update(balance=F("balance") - amount) == 1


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
        wallet_for(recharge.user)
        Wallet.objects.filter(user_id=recharge.user_id).update(balance=F("balance") + recharge.amount)

    recharge.refresh_from_db()
    if not moved and recharge.status != status:
        raise BusinessRuleError(
            "recharge_already_final",
            f"Recharge {reference} is already '{recharge.status}' and can't change to '{status}'.",
        )
    return recharge, bool(moved and status == Recharge.Status.SUCCESS)
