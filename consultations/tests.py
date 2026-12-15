import threading
import time
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock, skipUnless

from django.conf import settings
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.models import Sum
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from wallet.models import Recharge, Wallet, WalletTransaction
from wallet.services import handle_recharge_callback

from . import services
from .models import ConsultationSession, SessionCharge

MINUTE = settings.BILLING_MINUTE_SECONDS


class BillingTestCase(TestCase):
    """Shared setup: one user, one provider at Rs 50/min, and a clock the test controls."""

    def setUp(self):
        self.user = User.objects.create_user("asha", password="pw-12345678")
        self.provider = User.objects.create_user("dr_rao", password="pw-12345678", role="PROVIDER", rate_per_minute=50)
        self.as_user = self.client_for(self.user)
        self.as_provider = self.client_for(self.provider)

        self.now = timezone.now()
        patcher = mock.patch("django.utils.timezone.now", side_effect=lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def client_for(user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)

    def recharge(self, amount, client=None):
        """Full mock recharge: initiate, then the gateway's success callback."""
        r = (client or self.as_user).post("/api/wallet/recharges/", {"amount": amount}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        cb = APIClient().post(
            "/api/wallet/recharges/callback/",
            {"reference": r.data["reference"], "status": "success"},
            format="json",
            HTTP_X_WEBHOOK_SECRET=settings.RECHARGE_WEBHOOK_SECRET,
        )
        self.assertEqual(cb.status_code, 200, cb.data)
        return cb

    def balance(self, user=None):
        return Wallet.objects.get(user=user or self.user).balance

    def ledger(self, user=None):
        """(kind, amount, balance_after) oldest first, after checking the rows add up to the balance."""
        wallet = Wallet.objects.get(user=user or self.user)
        self.assertEqual(wallet.transactions.aggregate(total=Sum("amount"))["total"] or 0, wallet.balance)
        return [(t.kind, t.amount, t.balance_after) for t in wallet.transactions.order_by("id")]

    def act(self, client, session_id, action):
        return client.post(f"/api/sessions/{session_id}/{action}/", format="json")

    def accepted_session(self, provider=None):
        provider = provider or self.provider
        r = self.as_user.post("/api/sessions/", {"provider": provider.pk}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["status"], "assigned")
        r = self.act(self.client_for(provider), r.data["id"], "accept")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["status"], "accepted_by_provider")
        return r.data["id"]

    def running_session(self):
        session_id = self.accepted_session()
        r = self.act(self.as_user, session_id, "start")
        self.assertEqual(r.status_code, 200, r.data)
        return session_id


class RequiredScenarios(BillingTestCase):
    """The six scenarios listed in the assignment, in order."""

    def test_1_insufficient_balance_blocks_start(self):
        self.recharge(249)  # 5 minutes at Rs 50 needs 250
        session_id = self.accepted_session()

        r = self.act(self.as_user, session_id, "start")

        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["code"], "insufficient_balance")
        self.assertEqual(ConsultationSession.objects.get(pk=session_id).status, "accepted_by_provider")
        self.assertEqual(self.balance(), Decimal("249"))

    def test_2_happy_path(self):
        self.recharge(500)
        session_id = self.accepted_session()

        r = self.act(self.as_user, session_id, "start")
        self.assertEqual(r.data["status"], "in_progress")
        self.assertEqual(self.balance(), Decimal("450"))  # minute 1 is paid on start

        self.advance(MINUTE + 1)  # minute 2 has begun
        self.act(self.as_user, session_id, "bill")
        self.assertEqual(self.balance(), Decimal("400"))

        self.advance(45)  # still inside minute 2 (1:46)
        r = self.act(self.as_user, session_id, "end")

        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["status"], "completed")
        self.assertEqual(r.data["ended_by"], "user")
        self.assertEqual(r.data["billed_minutes"], 2)
        self.assertEqual(Decimal(r.data["amount_billed"]), Decimal("100"))
        self.assertEqual(r.data["talk_seconds"], MINUTE + 46)
        self.assertEqual(self.balance(), Decimal("400"))
        self.assertEqual([c["minute"] for c in r.data["charges"]], [1, 2])
        self.assertEqual(self.ledger(), [
            ("recharge", Decimal("500"), Decimal("500")),
            ("session_charge", Decimal("-50"), Decimal("450")),
            ("session_charge", Decimal("-50"), Decimal("400")),
        ])  # fmt: skip

    def test_3_balance_runs_out(self):
        self.recharge(290)  # enough to start; pays 5 minutes and leaves 40
        session_id = self.running_session()
        self.advance(1)
        for _ in range(4):  # bill just after each minute starts: minutes 2..5
            self.advance(MINUTE)
            self.act(self.as_user, session_id, "bill")
        self.assertEqual(self.balance(), Decimal("40"))

        self.advance(MINUTE)  # minute 6 starts; 40 can't pay 50
        r = self.act(self.as_user, session_id, "bill")

        self.assertEqual(r.data["status"], "completed")
        self.assertEqual(r.data["ended_by"], "system")
        self.assertEqual(r.data["end_reason"], "insufficient_balance")
        self.assertEqual(r.data["billed_minutes"], 5)
        self.assertEqual(r.data["talk_seconds"], 5 * MINUTE + 1)
        self.assertEqual(self.balance(), Decimal("40"))
        self.assertEqual(len(self.ledger()), 1 + 5)  # the recharge and 5 minutes; no row for minute 6

    def test_4_invalid_transition_returns_400(self):
        self.recharge(500)
        session_id = self.accepted_session()

        r = self.act(self.as_user, session_id, "end")  # not started yet

        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["code"], "invalid_transition")
        self.assertIn("accepted_by_provider", r.data["detail"])
        self.assertEqual(ConsultationSession.objects.get(pk=session_id).status, "accepted_by_provider")

    def test_5_duplicate_recharge_callback_credits_once(self):
        r = self.as_user.post("/api/wallet/recharges/", {"amount": "300"}, format="json")
        body = {"reference": r.data["reference"], "status": "success"}
        gateway = APIClient()
        headers = {"HTTP_X_WEBHOOK_SECRET": settings.RECHARGE_WEBHOOK_SECRET}

        first = gateway.post("/api/wallet/recharges/callback/", body, format="json", **headers)
        second = gateway.post("/api/wallet/recharges/callback/", body, format="json", **headers)

        self.assertEqual((first.status_code, first.data["credited"]), (200, True))
        self.assertEqual((second.status_code, second.data["credited"]), (200, False))
        self.assertEqual(second.data["callback_count"], 2)
        self.assertEqual(self.balance(), Decimal("300"))
        self.assertEqual(self.ledger(), [("recharge", Decimal("300"), Decimal("300"))])

    def test_6_duplicate_billing_charges_once(self):
        self.recharge(500)
        session_id = self.running_session()
        self.advance(MINUTE + 1)

        for _ in range(3):
            r = self.act(self.as_user, session_id, "bill")
            self.assertEqual(r.status_code, 200)

        self.assertEqual(r.data["billed_minutes"], 2)
        self.assertEqual(self.balance(), Decimal("400"))
        self.assertEqual(SessionCharge.objects.filter(session_id=session_id).count(), 2)
        self.assertEqual(len(self.ledger()), 1 + 2)


class StateMachine(BillingTestCase):
    def test_full_lifecycle_is_recorded(self):
        self.recharge(500)
        session_id = self.running_session()
        r = self.act(self.as_provider, session_id, "end")

        self.assertEqual(r.data["ended_by"], "provider")
        self.assertEqual(r.data["end_reason"], "provider_ended")
        self.assertEqual(
            [e["to_status"] for e in r.data["events"]],
            ["unassigned", "assigned", "accepted_by_provider", "in_progress", "completed"],
        )

    def test_assign_as_separate_step(self):
        r = self.as_user.post("/api/sessions/", {}, format="json")
        self.assertEqual(r.data["status"], "unassigned")
        r = self.as_user.post(f"/api/sessions/{r.data['id']}/assign/", {"provider": self.provider.pk}, format="json")
        self.assertEqual((r.data["status"], r.data["provider"]), ("assigned", "dr_rao"))

    def test_every_action_is_rejected_from_every_other_status(self):
        allowed_from = {
            "assign": ["unassigned"],
            "accept": ["assigned"],
            "decline": ["assigned"],
            "start": ["accepted_by_provider"],
            "end": ["in_progress"],
            "cancel": ["unassigned", "assigned", "accepted_by_provider"],
        }
        for action, allowed in allowed_from.items():
            client = self.as_provider if action in ("accept", "decline") else self.as_user
            for status in set(ConsultationSession.Status.values) - set(allowed):
                with self.subTest(action=action, status=status):
                    session = ConsultationSession.objects.create(
                        user=self.user, provider=self.provider, status=status, rate_per_minute=50, started_at=self.now
                    )
                    r = client.post(f"/api/sessions/{session.pk}/{action}/", {"provider": self.provider.pk}, format="json")
                    self.assertEqual((r.status_code, r.data["code"]), (400, "invalid_transition"))
                    session.delete()

    def test_provider_declines_then_user_reassigns(self):
        other = User.objects.create_user("meera", password="pw-12345678", role="PROVIDER", rate_per_minute=20)
        session_id = self.as_user.post("/api/sessions/", {"provider": self.provider.pk}, format="json").data["id"]

        r = self.act(self.as_provider, session_id, "decline")
        self.assertEqual((r.data["status"], r.data["provider"]), ("unassigned", None))

        r = self.as_user.post(f"/api/sessions/{session_id}/assign/", {"provider": other.pk}, format="json")
        self.assertEqual(r.data["status"], "assigned")

    def test_longest_allowed_username_fits_in_the_event_note(self):
        provider = User.objects.create_user("p" * 150, password="pw-12345678", role="PROVIDER", rate_per_minute=20)
        r = self.as_user.post("/api/sessions/", {"provider": provider.pk}, format="json")
        self.assertEqual(r.status_code, 201)
        r = self.act(self.client_for(provider), r.data["id"], "decline")
        self.assertEqual(r.status_code, 200)

    def test_cancel_before_start(self):
        session_id = self.accepted_session()
        r = self.act(self.as_user, session_id, "cancel")
        self.assertEqual(
            (r.data["status"], r.data["ended_by"], r.data["end_reason"]), ("cancelled", "user", "cancelled")
        )

    def test_only_one_in_progress_session_per_user(self):
        other = User.objects.create_user("meera", password="pw-12345678", role="PROVIDER", rate_per_minute=20)
        self.recharge(1000)
        first, second = self.accepted_session(), self.accepted_session(other)
        self.act(self.as_user, first, "start")

        r = self.act(self.as_user, second, "start")

        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["code"], "session_already_in_progress")

    def test_live_session_is_reported_before_low_balance(self):
        self.recharge(250)  # exactly enough for one start; 200 left once it runs
        first, second = self.accepted_session(), self.accepted_session()
        self.act(self.as_user, first, "start")

        r = self.act(self.as_user, second, "start")

        self.assertEqual(r.data["code"], "session_already_in_progress")

    def test_database_rejects_second_in_progress_session(self):
        self.recharge(1000)
        self.running_session()
        with self.assertRaises(IntegrityError), transaction.atomic():
            ConsultationSession.objects.create(user=self.user, provider=self.provider, status="in_progress")


class Permissions(BillingTestCase):
    def test_roles_are_enforced(self):
        session_id = self.as_user.post("/api/sessions/", {"provider": self.provider.pk}, format="json").data["id"]

        self.assertEqual(self.as_provider.post("/api/sessions/", {}, format="json").status_code, 403)
        self.assertEqual(self.act(self.as_user, session_id, "accept").status_code, 403)
        self.assertEqual(self.act(self.as_provider, session_id, "start").status_code, 403)

    def test_strangers_cannot_see_sessions(self):
        session_id = self.as_user.post("/api/sessions/", {"provider": self.provider.pk}, format="json").data["id"]
        stranger = self.client_for(User.objects.create_user("eve", password="pw-12345678"))

        self.assertEqual(stranger.get(f"/api/sessions/{session_id}/").status_code, 404)
        self.assertEqual(self.act(stranger, session_id, "cancel").status_code, 404)
        self.assertEqual(APIClient().get("/api/sessions/").status_code, 401)

    def test_can_only_assign_a_provider(self):
        session_id = self.as_user.post("/api/sessions/", {}, format="json").data["id"]
        not_provider = User.objects.create_user("ravi", password="pw-12345678")
        r = self.as_user.post(f"/api/sessions/{session_id}/assign/", {"provider": not_provider.pk}, format="json")
        self.assertEqual(r.status_code, 400)


class Billing(BillingTestCase):
    def test_rate_is_fixed_once_session_starts(self):
        self.recharge(500)
        session_id = self.running_session()
        r = self.as_provider.patch("/api/auth/me/", {"rate_per_minute": "80"}, format="json")
        self.assertEqual(r.data["rate_per_minute"], "80.00")

        self.advance(MINUTE + 1)
        r = self.act(self.as_user, session_id, "bill")

        self.assertEqual(r.data["rate_per_minute"], "50.00")
        self.assertEqual(self.balance(), Decimal("400"))

    def test_exactly_five_minutes_of_balance_is_enough_to_start(self):
        self.recharge(250)
        session_id = self.accepted_session()
        self.assertEqual(self.act(self.as_user, session_id, "start").status_code, 200)

    def test_missed_billing_runs_are_caught_up(self):
        self.recharge(500)
        session_id = self.running_session()

        self.advance(3 * MINUTE + 30)  # no billing for 3.5 minutes: minutes 2, 3, 4 are due
        r = self.act(self.as_user, session_id, "bill")

        self.assertEqual(r.data["billed_minutes"], 4)
        self.assertEqual(self.balance(), Decimal("300"))

    def test_fractional_rate_spends_the_whole_wallet(self):
        for rate in ("1.20", "49.99", "99.99"):  # these drift when the database stores decimals as floats
            with self.subTest(rate=rate):
                user = User.objects.create_user(f"user-{rate}", password="pw-12345678")
                self.provider.rate_per_minute = Decimal(rate)
                self.provider.save()
                self.recharge(str(Decimal(rate) * 5), self.client_for(user))
                session = services.create_session(user, self.provider)
                services.accept(session.pk, self.provider)
                services.start(session.pk, user)
                for _ in range(5):  # minutes 2 to 5 are paid, minute 6 can't be
                    self.advance(MINUTE + 1)
                    session = services.bill(session.pk)
                self.assertEqual((session.status, session.billed_minutes), ("completed", 5))
                self.assertEqual(self.balance(user), Decimal("0"))

    def test_end_survives_a_clock_that_runs_behind(self):
        self.recharge(500)
        session_id = self.running_session()
        self.advance(-3)  # "end" lands on a server whose clock is 3 seconds behind
        r = self.act(self.as_user, session_id, "end")
        self.assertEqual((r.status_code, r.data["talk_seconds"], r.data["billed_minutes"]), (200, 0, 1))

    def test_end_settles_the_started_minute(self):
        self.recharge(500)
        session_id = self.running_session()
        self.advance(MINUTE + 5)  # minute 2 started but nobody billed it yet

        r = self.act(self.as_user, session_id, "end")

        self.assertEqual(r.data["billed_minutes"], 2)
        self.assertEqual(self.balance(), Decimal("400"))

    def test_end_runs_out_of_money_while_settling(self):
        self.recharge(290)
        session_id = self.running_session()
        self.advance(6 * MINUTE)  # minutes 2..6 due, only 2..5 affordable

        r = self.act(self.as_user, session_id, "end")

        self.assertEqual((r.data["ended_by"], r.data["end_reason"]), ("system", "insufficient_balance"))
        self.assertEqual(self.balance(), Decimal("40"))

    def test_billing_a_finished_session_does_nothing(self):
        self.recharge(500)
        session_id = self.running_session()
        self.act(self.as_user, session_id, "end")
        self.advance(10 * MINUTE)

        r = self.act(self.as_user, session_id, "bill")

        self.assertEqual(r.data["billed_minutes"], 1)
        self.assertEqual(self.balance(), Decimal("450"))

    def test_database_rejects_charging_a_minute_twice(self):
        self.recharge(500)
        session = ConsultationSession.objects.get(pk=self.running_session())
        with self.assertRaises(IntegrityError), transaction.atomic():
            SessionCharge.objects.create(session=session, minute=1, amount=50, charged_at=self.now)

    def test_database_rejects_negative_balance(self):
        self.recharge(10)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Wallet.objects.filter(user=self.user).update(balance=-1)

    def test_bill_sessions_command(self):
        self.recharge(500)
        session_id = self.running_session()
        self.advance(MINUTE + 1)

        out = StringIO()
        call_command("bill_sessions", stdout=out)

        self.assertIn("billed 1 active session", out.getvalue())
        self.assertEqual(ConsultationSession.objects.get(pk=session_id).billed_minutes, 2)

    def test_one_broken_session_does_not_stop_the_billing_run(self):
        self.recharge(500)
        other = User.objects.create_user("ravi", password="pw-12345678")
        self.recharge(500, self.client_for(other))
        broken = self.running_session()
        healthy = services.create_session(other, self.provider).pk
        services.accept(healthy, self.provider)
        services.start(healthy, other)
        ConsultationSession.objects.filter(pk=broken).update(billed_minutes=0)  # minute 1 already has a charge
        self.advance(MINUTE + 1)

        with self.assertLogs("consultations.services", "ERROR"):
            services.bill_all_active()

        self.assertEqual(ConsultationSession.objects.get(pk=healthy).billed_minutes, 2)
        self.assertEqual(self.balance(), Decimal("450"))  # the broken one rolled back, nothing taken

    def test_ledger_refuses_to_charge_a_minute_twice(self):
        self.recharge(500)
        session_id = self.running_session()
        with self.assertRaises(IntegrityError), transaction.atomic():
            WalletTransaction.objects.create(
                wallet=Wallet.objects.get(user=self.user), kind="session_charge", amount=-50,
                balance_after=400, reference=f"session-{session_id}-minute-1",
            )  # fmt: skip


class Scale(BillingTestCase):
    def finished_session(self):
        session_id = self.running_session()
        self.advance(MINUTE + 1)
        self.act(self.as_user, session_id, "end")

    def queries_to_list_sessions(self):
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.as_user.get("/api/sessions/").status_code, 200)
        return len(ctx)

    def test_session_list_queries_do_not_grow_with_sessions(self):
        self.recharge(5000)
        self.finished_session()
        one = self.queries_to_list_sessions()
        for _ in range(5):
            self.finished_session()
        self.assertEqual(self.queries_to_list_sessions(), one)  # no N+1 on events, charges or users


@skipUnless(connection.vendor == "postgresql", "needs real row locks; run the suite with POSTGRES_DB set")
class Concurrency(TransactionTestCase):
    """Many threads hit the same minute / the same callback at the same moment."""

    THREADS = 8

    def run_together(self, fn):
        barrier = threading.Barrier(self.THREADS)

        def worker():
            try:
                barrier.wait()
                fn()
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(self.THREADS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    def test_parallel_billing_charges_each_minute_once(self):
        user = User.objects.create_user("asha", password="pw-12345678")
        provider = User.objects.create_user("dr_rao", password="pw-12345678", role="PROVIDER", rate_per_minute=50)
        Wallet.objects.create(user=user, balance=450)
        session = ConsultationSession.objects.create(
            user=user, provider=provider, status="in_progress", rate_per_minute=50,
            started_at=timezone.now() - timedelta(seconds=MINUTE + 1), billed_minutes=1, amount_billed=50,
        )  # fmt: skip

        self.run_together(lambda: services.bill(session.pk))

        session.refresh_from_db()
        self.assertEqual(session.billed_minutes, 2)
        self.assertEqual(Wallet.objects.get(user=user).balance, Decimal("400"))
        self.assertEqual(SessionCharge.objects.filter(session=session).count(), 1)
        self.assertEqual(WalletTransaction.objects.filter(kind="session_charge").count(), 1)

    def test_end_waits_for_a_billing_run_on_the_same_session(self):
        """Without the row lock, the slow billing run would save its old copy and reopen the ended session."""
        user = User.objects.create_user("asha", password="pw-12345678")
        session = ConsultationSession.objects.create(
            user=user, status="in_progress", rate_per_minute=50, started_at=timezone.now(), billed_minutes=1
        )
        real_bill, billing = services._bill, threading.Event()

        def slow_first_bill(session, now):
            real_bill(session, now)
            if not billing.is_set():
                billing.set()
                time.sleep(0.5)

        def billing_run():
            try:
                services.bill(session.pk)
            finally:
                connection.close()

        with mock.patch.object(services, "_bill", slow_first_bill):
            thread = threading.Thread(target=billing_run)
            thread.start()
            self.assertTrue(billing.wait(5))
            services.end(session.pk, user)
            thread.join()

        session.refresh_from_db()
        self.assertEqual(session.status, "completed")

    def test_parallel_duplicate_callbacks_credit_once(self):
        user = User.objects.create_user("asha", password="pw-12345678")
        recharge = Recharge.objects.create(user=user, amount=300)

        self.run_together(lambda: handle_recharge_callback(recharge.reference, "success"))

        self.assertEqual(Wallet.objects.get(user=user).balance, Decimal("300"))
        self.assertEqual(Recharge.objects.get(pk=recharge.pk).callback_count, self.THREADS)
        self.assertEqual(WalletTransaction.objects.filter(reference=recharge.reference).count(), 1)
