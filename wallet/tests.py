from decimal import Decimal

from django.conf import settings
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User

from .models import Wallet

CALLBACK = "/api/wallet/recharges/callback/"
SECRET = {"HTTP_X_WEBHOOK_SECRET": settings.RECHARGE_WEBHOOK_SECRET}


class RechargeFlow(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("asha", password="pw-12345678")
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.gateway = APIClient()

    def initiate(self, amount="100"):
        return self.client.post("/api/wallet/recharges/", {"amount": amount}, format="json")

    def callback(self, reference, status, headers=SECRET):
        return self.gateway.post(CALLBACK, {"reference": reference, "status": status}, format="json", **headers)

    def balance(self):
        return self.client.get("/api/wallet/").data["balance"]

    def test_wallet_starts_empty(self):
        self.assertEqual(self.balance(), "0.00")

    def test_initiate_leaves_recharge_pending(self):
        r = self.initiate("250.50")
        self.assertEqual((r.status_code, r.data["status"]), (201, "pending"))
        self.assertTrue(r.data["reference"].startswith("rch_"))
        self.assertEqual(self.balance(), "0.00")

    def test_success_callback_credits(self):
        ref = self.initiate("250.50").data["reference"]
        r = self.callback(ref, "success")
        self.assertEqual((r.data["status"], r.data["credited"]), ("success", True))
        self.assertEqual(self.balance(), "250.50")

    def test_failed_callback_does_not_credit(self):
        ref = self.initiate().data["reference"]
        r = self.callback(ref, "failed")
        self.assertEqual((r.data["status"], r.data["credited"]), ("failed", False))
        self.assertEqual(self.balance(), "0.00")

    def test_final_status_cannot_flip(self):
        ref = self.initiate().data["reference"]
        self.callback(ref, "failed")
        r = self.callback(ref, "success")
        self.assertEqual((r.status_code, r.data["code"]), (400, "recharge_already_final"))
        self.assertEqual(self.balance(), "0.00")

    def test_callback_needs_the_webhook_secret(self):
        ref = self.initiate().data["reference"]
        self.assertEqual(self.callback(ref, "success", headers={}).status_code, 403)
        self.assertEqual(self.callback(ref, "success", headers={"HTTP_X_WEBHOOK_SECRET": "nope"}).status_code, 403)
        self.assertEqual(self.balance(), "0.00")

    def test_unknown_reference(self):
        self.assertEqual(self.callback("rch_missing", "success").status_code, 404)

    def test_amount_is_validated(self):
        for bad in ["0", "-5", "100000.01", "10.123", "abc"]:
            self.assertEqual(self.initiate(bad).status_code, 400, bad)

    def test_users_only_see_their_own_recharges(self):
        self.initiate()
        other = APIClient()
        other.force_authenticate(User.objects.create_user("ravi", password="pw-12345678"))
        self.assertEqual(other.get("/api/wallet/recharges/").data["count"], 0)
        self.assertEqual(self.client.get("/api/wallet/recharges/").data["count"], 1)

    def test_many_duplicate_callbacks_credit_once(self):
        ref = self.initiate("100").data["reference"]
        credited = [self.callback(ref, "success").data["credited"] for _ in range(5)]
        self.assertEqual(credited, [True, False, False, False, False])
        self.assertEqual(Wallet.objects.get(user=self.user).balance, Decimal("100"))
