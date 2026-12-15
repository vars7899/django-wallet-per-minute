"""Session lifecycle and per-minute billing.

Billing model: prepaid, per started minute. Minute 1 is charged the moment the
session starts; minute N is charged as soon as it begins. If the wallet can't
pay for the minute that is starting, the system ends the session instead, so
the wallet never goes negative and the user never talks for unpaid minutes
(beyond the delay between two billing runs).

Every write happens inside a transaction that holds a row lock on the session
(SELECT ... FOR UPDATE), so a billing run, an "end" request and a "start"
request for the same session run one after another, never interleaved.
"""

import logging
import math

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from accounts.models import User
from config.errors import BusinessRuleError
from wallet.services import debit, wallet_for

from .models import ConsultationSession as Session
from .models import SessionCharge, SessionEvent

logger = logging.getLogger(__name__)

S = Session.Status
Actor = Session.Actor


def _locked(pk):
    # of=("self",): lock only the session row. Postgres can't lock the nullable side of the provider join.
    return Session.objects.select_for_update(of=("self",)).select_related("provider").get(pk=pk)


def _role(session, actor):
    """Which side of the session `actor` is on, or 403 if they need a role they don't have."""
    if actor.pk == session.user_id:
        return Actor.USER
    if actor.pk == session.provider_id:
        return Actor.PROVIDER
    raise PermissionDenied("You are not part of this session.")


def _require(session, actor, *roles):
    role = _role(session, actor)
    if role not in roles:
        raise PermissionDenied(f"Only the session's {' or '.join(roles)} can do this.")
    return role


def _move(session, to, actor, now, note=""):
    session.check_transition(to)
    SessionEvent.objects.create(
        session=session, from_status=session.status, to_status=to, actor=actor, note=note, at=now
    )
    session.status = to


def _finish(session, now, ended_by, reason):
    _move(session, S.COMPLETED, ended_by, now, note=Session.EndReason(reason).label)
    session.ended_at = now
    session.ended_by = ended_by
    session.end_reason = reason
    # max: "end" can reach a server whose clock is slightly behind the one that started the session.
    session.talk_seconds = max(0, int((now - session.started_at).total_seconds()))


def minutes_started(session, now):
    """How many billable minutes have begun by `now`. 0:00-1:00 is minute 1, 1:00.001 starts minute 2."""
    elapsed = (now - session.started_at).total_seconds()
    return max(1, math.ceil(elapsed / settings.BILLING_MINUTE_SECONDS))


def _bill(session, now):
    """Charge every started minute that isn't charged yet. Caller holds the session lock and saves."""
    due = minutes_started(session, now)
    while session.billed_minutes < due:
        minute = session.billed_minutes + 1
        if not debit(session.user_id, session.rate_per_minute, reference=f"session-{session.pk}-minute-{minute}"):
            _finish(session, now, Actor.SYSTEM, Session.EndReason.INSUFFICIENT_BALANCE)
            return
        # If this minute was somehow charged already, the unique ledger reference and the
        # unique (session, minute) charge raise, and the whole transaction, debit included, rolls back.
        SessionCharge.objects.create(session=session, minute=minute, amount=session.rate_per_minute, charged_at=now)
        session.billed_minutes = minute
        session.amount_billed += session.rate_per_minute


# Actions


@transaction.atomic
def create_session(user, provider=None):
    if user.role != User.Role.USER:
        raise PermissionDenied("Only users can book sessions.")
    now = timezone.now()
    session = Session.objects.create(user=user)
    SessionEvent.objects.create(session=session, to_status=S.UNASSIGNED, actor=Actor.USER, at=now)
    if provider:
        return assign(session.pk, user, provider)
    return session


@transaction.atomic
def assign(pk, actor, provider):
    session = _locked(pk)
    _require(session, actor, Actor.USER)
    _move(session, S.ASSIGNED, Actor.USER, timezone.now(), note=f"to {provider.username}")
    session.provider = provider
    session.save()
    return session


@transaction.atomic
def decline(pk, actor):
    session = _locked(pk)
    _require(session, actor, Actor.PROVIDER)
    _move(session, S.UNASSIGNED, Actor.PROVIDER, timezone.now(), note=f"{session.provider.username} declined")
    session.provider = None
    session.save()
    return session


@transaction.atomic
def accept(pk, actor):
    session = _locked(pk)
    _require(session, actor, Actor.PROVIDER)
    _move(session, S.ACCEPTED, Actor.PROVIDER, timezone.now())
    session.save()
    return session


@transaction.atomic
def start(pk, actor):
    now = timezone.now()
    session = _locked(pk)
    _require(session, actor, Actor.USER)
    session.check_transition(S.IN_PROGRESS)

    # Checked before the balance: with a live session, topping up wouldn't help, so say so.
    if Session.objects.filter(user_id=session.user_id, status=S.IN_PROGRESS).exists():
        raise BusinessRuleError("session_already_in_progress", "You already have a session in progress. End it first.")
    rate = session.provider.rate_per_minute
    needed = rate * settings.MIN_START_MINUTES
    balance = wallet_for(session.user).balance
    if balance < needed:
        raise BusinessRuleError(
            "insufficient_balance",
            f"Starting needs at least {needed} ({settings.MIN_START_MINUTES} minutes at {rate}/min). "
            f"Wallet balance is {balance}.",
        )

    _move(session, S.IN_PROGRESS, Actor.USER, now, note=f"rate fixed at {rate}/min")
    session.rate_per_minute = rate
    session.started_at = now
    try:
        with transaction.atomic():
            session.save()
    except IntegrityError:  # lost a race with another "start" for the same user
        raise BusinessRuleError(
            "session_already_in_progress", "You already have a session in progress. End it first."
        ) from None

    _bill(session, now)  # minute 1 is paid up front
    session.save()
    return session


@transaction.atomic
def end(pk, actor):
    now = timezone.now()
    session = _locked(pk)
    role = _require(session, actor, Actor.USER, Actor.PROVIDER)
    session.check_transition(S.COMPLETED)
    _bill(session, now)  # settle any started minute first; this may end the session for lack of balance
    if session.status == S.IN_PROGRESS:
        reason = Session.EndReason.USER_ENDED if role == Actor.USER else Session.EndReason.PROVIDER_ENDED
        _finish(session, now, role, reason)
    session.save()
    return session


@transaction.atomic
def cancel(pk, actor):
    now = timezone.now()
    session = _locked(pk)
    role = _require(session, actor, Actor.USER, Actor.PROVIDER)
    _move(session, S.CANCELLED, role, now)
    session.ended_at = now
    session.ended_by = role
    session.end_reason = Session.EndReason.CANCELLED
    session.save()
    return session


@transaction.atomic
def bill(pk):
    """The periodic billing operation. Idempotent: running it again for the same minute charges nothing."""
    now = timezone.now()
    session = _locked(pk)
    if session.status == S.IN_PROGRESS:
        _bill(session, now)
        session.save()
    return session


def bill_all_active():
    """Bill every in-progress session. Returns how many were checked."""
    ids = list(Session.objects.filter(status=S.IN_PROGRESS).values_list("pk", flat=True))
    for pk in ids:
        try:
            bill(pk)
        except Exception:  # one broken session must not stop billing for everyone else
            logger.exception("Billing session %s failed", pk)
    return len(ids)
