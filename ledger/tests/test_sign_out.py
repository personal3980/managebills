from unittest.mock import patch

from django.test import Client

from .base import LedgerCase


class SignOutTests(LedgerCase):
    def setUp(self):
        self.browser = Client(enforce_csrf_checks=True)

    def test_signed_out_visitors_reach_sign_in(self):
        for url in ("/", "/logout", "/logout/"):
            with self.subTest(url=url):
                self.assertRedirects(self.browser.get(url), "/login/")

    def test_both_urls_require_confirmation_and_a_valid_csrf_token(self):
        for url in ("/logout", "/logout/"):
            with self.subTest(url=url):
                self.browser.force_login(self.user)
                page = self.browser.get(url)
                self.assertContains(page, "Sign out of ManageBills?")
                self.assertContains(page, 'action="/logout/"')
                self.assertIn("no-store", page["Cache-Control"])
                self.assertEqual(self.browser.head(url).status_code, 200)
                self.assertEqual(self.browser.post(url).status_code, 403)
                self.assertContains(self.browser.get("/"), 'aria-label="Sign out"')
                token = self.browser.cookies["csrftoken"].value
                response = self.browser.post(url, {"csrfmiddlewaretoken": token})
                self.assertRedirects(response, "/login/")
                self.assertRedirects(self.browser.get("/"), "/login/")

    @patch("ledger.services.vectors.sync")
    def test_demo_keeps_its_workspace_until_exit(self, sync):
        self.browser.get("/login/")
        token = self.browser.cookies["csrftoken"].value
        self.assertRedirects(self.browser.post("/demo/", {"csrfmiddlewaretoken": token}), "/")
        demo_id = self.browser.session["demo_id"]
        self.assertContains(self.browser.get("/logout"), "Exit the demo?")
        self.assertEqual(self.browser.session["demo_id"], demo_id)
        self.assertContains(self.browser.get("/"), "Exit demo")
        self.assertRedirects(
            self.browser.post("/logout/", {"csrfmiddlewaretoken": token}), "/login/"
        )
        self.assertNotIn("demo_id", self.browser.session)
        self.assertRedirects(self.browser.get("/"), "/login/")
