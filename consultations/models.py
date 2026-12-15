from django.conf import settings
from django.db import models
from django.db.models import Q

from config.errors import BusinessRuleError


class ConsultationSession(models.Model):
    class Status(models.TextChoices):
        UNASSIGNED = "unassigned"
        ASSIGNED = "assigned"
        ACCEPTED = "accepted_by_provider"
        IN_PROGRESS = "in_progress"
        COMPLETED = "completed"
        CANCELLED = "cancelled"

    class Actor(models.TextChoices):
        USER = "user"
        PROVIDER = "provider"
        SYSTEM = "system"

    class EndReason(models.TextChoices):
        USER_ENDED = "user_ended", "Ended by user"
        PROVIDER_ENDED = "provider_ended", "Ended by provider"
        INSUFFICIENT_BALANCE = "insufficient_balance", "Insufficient balance"
        CANCELLED = "cancelled", "Cancelled before start"

    # The whole state machine. Anything not listed here is rejected with HTTP 400.
    TRANSITIONS = {
        Status.UNASSIGNED: {Status.ASSIGNED, Status.CANCELLED},
        Status.ASSIGNED: {Status.ACCEPTED, Status.UNASSIGNED, Status.CANCELLED},  # -> unassigned: provider declined
        Status.ACCEPTED: {Status.IN_PROGRESS, Status.CANCELLED},
        Status.IN_PROGRESS: {Status.COMPLETED},
    }
    ACTION_FOR = {
        Status.ASSIGNED: "assign",
        Status.UNASSIGNED: "decline",
        Status.ACCEPTED: "accept",
        Status.IN_PROGRESS: "start",
        Status.COMPLETED: "end",
        Status.CANCELLED: "cancel",
    }

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sessions")
    provider = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="provider_sessions"
    )
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.UNASSIGNED)

    # Copied from the provider when the session starts and never changed after.
    rate_per_minute = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    billed_minutes = models.PositiveIntegerField(default=0)
    amount_billed = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    talk_seconds = models.PositiveIntegerField(null=True, blank=True)

    ended_by = models.CharField(max_length=8, choices=Actor.choices, blank=True)
    end_reason = models.CharField(max_length=24, choices=EndReason.choices, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            # Backs up the service-level check against two concurrent "start" requests.
            models.UniqueConstraint(
                fields=["user"], condition=Q(status="in_progress"), name="one_in_progress_session_per_user"
            ),
        ]

    def __str__(self):
        return f"Session {self.pk} ({self.status})"

    @property
    def is_final(self):
        return self.status not in self.TRANSITIONS

    def next_statuses(self):
        return sorted(self.TRANSITIONS.get(self.status, ()))

    def check_transition(self, to):
        if to not in self.TRANSITIONS.get(self.status, ()):
            allowed = ", ".join(self.next_statuses()) or "none, the session is finished"
            raise BusinessRuleError(
                "invalid_transition",
                f"Can't {self.ACTION_FOR[to]} a session that is '{self.status}'. Allowed next states: {allowed}.",
            )


class SessionEvent(models.Model):
    """Audit trail: one row per state change."""

    session = models.ForeignKey(ConsultationSession, on_delete=models.CASCADE, related_name="events")
    from_status = models.CharField(max_length=24, blank=True)
    to_status = models.CharField(max_length=24)
    actor = models.CharField(max_length=8, choices=ConsultationSession.Actor.choices)
    note = models.CharField(max_length=200, blank=True)  # fits a 150-character username
    at = models.DateTimeField()

    class Meta:
        ordering = ["at", "id"]


class SessionCharge(models.Model):
    """One row per billed minute. The unique constraint makes charging a minute twice impossible."""

    session = models.ForeignKey(ConsultationSession, on_delete=models.CASCADE, related_name="charges")
    minute = models.PositiveIntegerField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    charged_at = models.DateTimeField()

    class Meta:
        ordering = ["minute"]
        constraints = [models.UniqueConstraint(fields=["session", "minute"], name="charge_each_minute_once")]
