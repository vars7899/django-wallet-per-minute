import time

from django.core.management.base import BaseCommand

from consultations.services import bill_all_active


class Command(BaseCommand):
    help = "Bill every in-progress session once, or keep doing it with --every SECONDS."

    def add_arguments(self, parser):
        parser.add_argument("--every", type=float, metavar="SECONDS", help="Repeat forever with this pause.")

    def handle(self, *args, every=None, **options):
        # A sleep loop is enough for the synchronous billing the brief allows.
        # In production, call bill_all_active() from Celery beat or cron instead.
        while True:
            n = bill_all_active()
            self.stdout.write(f"billed {n} active session(s)")
            if not every:
                return
            time.sleep(every)
