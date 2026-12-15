from django.test import TestCase
from rest_framework.test import APIClient


class Auth(TestCase):
    def setUp(self):
        self.client = APIClient()

    def register(self, **data):
        return self.client.post("/api/auth/register/", {"password": "pw-12345678", **data}, format="json")

    def test_register_user_gets_token_and_wallet(self):
        r = self.register(username="asha", role="USER")
        self.assertEqual(r.status_code, 201, r.data)
        self.client.credentials(HTTP_AUTHORIZATION="Token " + r.data["token"])
        self.assertEqual(self.client.get("/api/wallet/").data["balance"], "0.00")
        self.assertEqual(self.client.get("/api/auth/me/").data["role"], "USER")

    def test_provider_needs_a_rate(self):
        self.assertEqual(self.register(username="dr_rao", role="PROVIDER").status_code, 400)
        self.assertEqual(self.register(username="dr_rao", role="PROVIDER", rate_per_minute="100001").status_code, 400)
        r = self.register(username="dr_rao", role="PROVIDER", rate_per_minute="50")
        self.assertEqual((r.status_code, r.data["user"]["rate_per_minute"]), (201, "50.00"))

    def test_user_rate_is_ignored(self):
        r = self.register(username="asha", role="USER", rate_per_minute="50")
        self.assertIsNone(r.data["user"]["rate_per_minute"])

    def test_login(self):
        self.register(username="asha", role="USER")
        ok = self.client.post("/api/auth/login/", {"username": "asha", "password": "pw-12345678"}, format="json")
        bad = self.client.post("/api/auth/login/", {"username": "asha", "password": "wrong"}, format="json")
        self.assertEqual((ok.status_code, bad.status_code), (200, 401))

    def test_malformed_login_is_a_400(self):
        for body in ([], {}, {"username": "asha"}, {"username": {"a": 1}, "password": "x"}):
            self.assertEqual(self.client.post("/api/auth/login/", body, format="json").status_code, 400, body)

    def test_providers_list_shows_minimum_to_start(self):
        self.register(username="dr_rao", role="PROVIDER", rate_per_minute="50")
        token = self.register(username="asha", role="USER").data["token"]
        self.client.credentials(HTTP_AUTHORIZATION="Token " + token)
        [p] = self.client.get("/api/providers/").data["results"]
        self.assertEqual((p["username"], p["min_balance_to_start"]), ("dr_rao", "250.00"))

    def test_providers_list_is_public(self):
        self.register(username="dr_rao", role="PROVIDER", rate_per_minute="50")
        self.client.credentials()
        self.assertEqual(self.client.get("/api/providers/").data["count"], 1)

    def test_provider_can_change_rate_user_cannot(self):
        token = self.register(username="dr_rao", role="PROVIDER", rate_per_minute="50").data["token"]
        self.client.credentials(HTTP_AUTHORIZATION="Token " + token)
        r = self.client.patch("/api/auth/me/", {"rate_per_minute": "80"}, format="json")
        self.assertEqual((r.status_code, r.data["rate_per_minute"]), (200, "80.00"))
        self.assertEqual(self.client.patch("/api/auth/me/", {"rate_per_minute": "0"}, format="json").status_code, 400)

        token = self.register(username="asha", role="USER").data["token"]
        self.client.credentials(HTTP_AUTHORIZATION="Token " + token)
        self.assertEqual(self.client.patch("/api/auth/me/", {"rate_per_minute": "80"}, format="json").status_code, 403)
