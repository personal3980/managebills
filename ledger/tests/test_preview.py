"""The hosted test site relaxes only the integrations needed for sandbox use."""

import os
from runpy import run_path
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, TestCase, override_settings

from ledger import captcha, razorpay
from ledger.models import EmailChallenge

from .base import post_with_captcha
from .test_onboarding import FORM


def hosted_settings(**overrides):
    env = {
        "MB_PRODUCTION": "1",
        "MB_PREVIEW": "1",
        "SITE_URL": "https://bills.example.com",
        "ALLOWED_HOSTS": "127.0.0.1,bills.example.com",
        "DJANGO_SECRET_KEY": "x" * 64,
        "MYSQL_CA": "/trust/ca.pem",
        "MYSQL_PASSWORD": "y" * 64,
        "SCANNER_HOST": "scanner",
    }
    with patch.dict(os.environ, env | overrides, clear=True), patch("dotenv.load_dotenv"):
        return run_path(str(settings.BASE_DIR / "config/settings.py"))


class HostedSettingsTests(SimpleTestCase):
    def test_empty_integrations_only_work_in_preview(self):
        preview = hosted_settings()
        self.assertTrue(preview["PRODUCTION"] and preview["PREVIEW"])
        self.assertTrue(preview["SESSION_COOKIE_SECURE"] and preview["CSRF_COOKIE_SECURE"])
        self.assertFalse(preview["VERIFY_EMAIL"])
        with self.assertRaisesRegex(ImproperlyConfigured, "SMTP"):
            hosted_settings(MB_PREVIEW="0")
        mail = {"EMAIL_HOST": "smtp.example.com", "DEFAULT_FROM_EMAIL": "test@example.com"}
        self.assertTrue(hosted_settings(**mail)["VERIFY_EMAIL"])
        with self.assertRaisesRegex(ImproperlyConfigured, "Turnstile"):
            hosted_settings(MB_PREVIEW="0", **mail)

    def test_preview_keeps_security_checks(self):
        for override in [
            {"SITE_URL": "http://bills.example.com"},
            {"ALLOWED_HOSTS": "*"},
            {"DJANGO_DEBUG": "1"},
            {"MYSQL_CA": ""},
            {"SCANNER_HOST": ""},
            {"TURNSTILE_SITE_KEY": "missing-secret"},
            {"TURNSTILE_SITE_KEY": "1x000000dummy", "TURNSTILE_SECRET_KEY": "dummy"},
            {"EMAIL_HOST": "smtp.example.com"},
        ]:
            with self.subTest(override=override), self.assertRaises(ImproperlyConfigured):
                hosted_settings(**override)

    def test_preview_and_live_payment_keys_are_not_interchangeable(self):
        checkout = {"RAZORPAY_KEY_ID": "rzp_test_example", "RAZORPAY_KEY_SECRET": "fixture"}
        live = {
            "MB_PREVIEW": "0",
            "EMAIL_HOST": "smtp.example.com",
            "DEFAULT_FROM_EMAIL": "test@example.com",
            "TURNSTILE_SITE_KEY": "widget",
            "TURNSTILE_SECRET_KEY": "secret",
            "RAZORPAY_WEBHOOK_SECRET": "webhook",
        }
        self.assertTrue(hosted_settings(**checkout)["PREVIEW"])
        with self.assertRaisesRegex(ImproperlyConfigured, "live Razorpay"):
            hosted_settings(**live, **checkout)
        checkout["RAZORPAY_KEY_ID"] = "rzp_live_example"
        self.assertFalse(hosted_settings(**live, **checkout)["PREVIEW"])
        with self.assertRaisesRegex(ImproperlyConfigured, "test key pair"):
            hosted_settings(**checkout)


@override_settings(
    PRODUCTION=True,
    PREVIEW=True,
    VERIFY_EMAIL=False,
    RAZORPAY_KEY_ID="rzp_test_example",
    RAZORPAY_KEY_SECRET="fixture",
)
class PreviewSignupTests(TestCase):
    def test_preview_pages_have_no_site_banner(self):
        for url in ("/login/", "/signup/"):
            with self.subTest(url=url):
                self.assertNotContains(self.client.get(url), "preview-notice")

    def test_signup_still_requires_captcha_and_skips_email(self):
        self.assertContains(self.client.post("/signup/", FORM), captcha.RETRY)
        with patch("ledger.verification.send_code") as send:
            self.assertRedirects(post_with_captcha(self.client, "/signup/", FORM), "/purchase/")
            send.assert_not_called()
        self.assertFalse(EmailChallenge.objects.exists())
        self.assertTrue(razorpay.test_mode())
        with self.settings(RAZORPAY_KEY_ID="rzp_live_example"):
            self.assertFalse(razorpay.configured())

    @override_settings(PREVIEW=False)
    def test_live_rejects_local_captcha_and_test_keys(self):
        self.assertContains(post_with_captcha(self.client, "/signup/", FORM), captcha.RETRY)
        self.assertFalse(razorpay.configured())
