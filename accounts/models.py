from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q


class User(AbstractUser):
    class Role(models.TextChoices):
        USER = "USER", "User"
        PROVIDER = "PROVIDER", "Provider"

    role = models.CharField(max_length=8, choices=Role.choices, default=Role.USER)
    # Providers only. A session copies this value when it starts, so editing it
    # later never changes the price of a session that is already running.
    rate_per_minute = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                name="provider_has_positive_rate",
                condition=Q(role="USER") | Q(rate_per_minute__gt=0),
            )
        ]

    @property
    def is_provider(self):
        return self.role == self.Role.PROVIDER

    @property
    def min_balance_to_start(self):
        return self.rate_per_minute * settings.MIN_START_MINUTES if self.is_provider else None
