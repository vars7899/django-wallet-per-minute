from decimal import Decimal

from django.core.management.base import BaseCommand
from rest_framework.authtoken.models import Token

from accounts.models import User
from wallet.services import wallet_for

PASSWORD = "demo-pass-123"
ACCOUNTS = [
    ("asha", User.Role.USER, None),
    ("ravi", User.Role.USER, None),
    ("dr_rao", User.Role.PROVIDER, Decimal("50")),
    ("meera", User.Role.PROVIDER, Decimal("20")),
]


class Command(BaseCommand):
    help = f"Create demo users and providers (password: {PASSWORD}). Safe to run more than once."

    def handle(self, *args, **options):
        for username, role, rate in ACCOUNTS:
            user, created = User.objects.get_or_create(
                username=username, defaults={"role": role, "rate_per_minute": rate}
            )
            if created:
                user.set_password(PASSWORD)
                user.save()
            wallet_for(user)
            token, _ = Token.objects.get_or_create(user=user)
            rate_note = f" @ Rs {rate}/min" if rate else ""
            self.stdout.write(f"{role:<8} {username:<8}{rate_note:<14} token {token.key}")
        self.stdout.write(self.style.SUCCESS(f"Password for all demo accounts: {PASSWORD}"))
