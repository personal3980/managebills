import re
import time
from unittest.mock import patch

import httpx
from django.contrib.auth import get_user_model
from django.test import Client as Browser
from django.test import TestCase, override_settings
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from ledger import captcha
from ledger.models import Client

from .base import post_with_captcha
from .test_onboarding import FORM


def ticket(page):
    return re.search(r'name="captcha_ticket" value="([^"]+)"', page.content.decode())[1]


class LocalCaptchaTests(TestCase):
    def setUp(self):
        mock = patch.object(captcha, "local_code", return_value="047183")
        mock.start()
        self.addCleanup(mock.stop)
        self.login = {"username": "owner", "password": "test-private-credentials"}
        self.user = get_user_model().objects.create_user(**self.login)

    def test_frontend_sign_in_requires_check_before_password(self):
        page = self.client.get("/login/")
        self.assertContains(page, "data:image/png;base64,")
        self.assertNotContains(page, "047183")
        payload = self.login | {"captcha_ticket": ticket(page)}
        with patch("django.contrib.auth.forms.authenticate") as auth:
            self.assertContains(self.client.post("/login/", self.login), captcha.RETRY)
            self.assertContains(
                self.client.post("/login/", payload | {"captcha_code": "000000"}), captcha.RETRY
            )
            self.assertContains(
                self.client.post("/login/", payload | {"captcha_code": "047183"}), captcha.RETRY
            )
            auth.assert_not_called()
        self.assertEqual(post_with_captcha(self.client, "/login/", self.login).status_code, 302)
        self.assertEqual(self.client.session["_auth_user_id"], str(self.user.pk))

    def test_session_action_and_expiration(self):
        payload = FORM | {
            "captcha_ticket": ticket(self.client.get("/signup/")),
            "captcha_code": "047183",
        }
        self.assertContains(Browser().post("/signup/", payload), captcha.RETRY)
        self.assertContains(self.client.post("/login/", payload), captcha.RETRY)
        with patch("django.core.signing.time.time", return_value=time.time() + 310):
            self.assertContains(self.client.post("/signup/", payload), captcha.RETRY)
        self.assertFalse(Client.objects.exists())

    def test_signup_does_not_create_user_or_send_email_without_check(self):
        with patch("ledger.verification.send_code") as send:
            self.assertContains(self.client.post("/signup/", FORM), captcha.RETRY)
            self.assertFalse(get_user_model().objects.filter(username=FORM["username"]).exists())
            send.assert_not_called()

    def test_audio_and_refresh(self):
        browser = Browser(enforce_csrf_checks=True)
        page = browser.get("/signup/")
        token = ticket(page)
        audio = f"/captcha/signup/audio/?ticket={token}"
        res = browser.get(audio)
        self.assertEqual(res["Content-Type"], "audio/wav")
        self.assertTrue(res.content.startswith(b"RIFF"))
        self.assertIn("no-store", res["Cache-Control"])
        self.assertEqual(Browser().get(audio).status_code, 404)
        path = "/captcha/signup/refresh/"
        self.assertEqual(browser.post(path, {"captcha_ticket": token}).status_code, 403)
        csrf = browser.cookies["csrftoken"].value
        refreshed = browser.post(path, {"captcha_ticket": token}, HTTP_X_CSRFTOKEN=csrf).json()
        self.assertNotEqual(refreshed["ticket"], token)
        data = FORM | {"captcha_code": "047183", "csrfmiddlewaretoken": csrf}
        self.assertContains(
            browser.post("/signup/", data | {"captcha_ticket": token}), captcha.RETRY
        )
        self.assertEqual(
            browser.post("/signup/", data | {"captcha_ticket": refreshed["ticket"]}).status_code,
            302,
        )

    def test_admin_login_and_account_creation(self):
        self.user.is_superuser = True
        self.user.is_staff = True
        self.user.save()
        device = TOTPDevice.objects.create(user=self.user, name="phone")
        data = self.login | {"otp_token": f"{totp(device.bin_key):06d}"}
        self.assertContains(self.client.post("/admin/login/", data), captcha.RETRY)
        self.assertEqual(post_with_captcha(self.client, "/admin/login/", data).status_code, 302)
        user_path = "/admin/auth/user/add/"
        details = {
            "username": "new-admin-user",
            "usable_password": "true",
            "password1": FORM["password1"],
            "password2": FORM["password1"],
        }
        self.assertContains(self.client.post(user_path, details), captcha.RETRY)
        self.assertFalse(get_user_model().objects.filter(username="new-admin-user").exists())
        self.assertEqual(post_with_captcha(self.client, user_path, details).status_code, 302)
        self.assertTrue(get_user_model().objects.filter(username="new-admin-user").exists())
        client_path = "/admin/ledger/client/add/"
        details = {"name": "Example", "currency": "INR", "active": "on", "fiscal_month": "4"}
        self.assertContains(self.client.post(client_path, details), captcha.RETRY)
        self.assertFalse(Client.objects.exists())
        self.assertEqual(post_with_captcha(self.client, client_path, details).status_code, 302)
        self.assertEqual(Client.objects.get().name, "Example")
        self.assertNotContains(
            self.client.get(f"/admin/ledger/client/{Client.objects.get().pk}/change/"),
            "captcha_ticket",
        )

    def test_demo_and_public_admin_signup_unchanged(self):
        self.assertEqual(self.client.get("/admin/signup/").status_code, 302)
        with patch("ledger.services.vectors.sync"):
            self.assertEqual(self.client.post("/demo/").status_code, 302)


@override_settings(
    TURNSTILE_SITE_KEY="widget-example", TURNSTILE_SECRET_KEY="secret-example", PRODUCTION=True
)
class ManagedCaptchaTests(TestCase):
    def setUp(self):
        self.post = patch.object(captcha.httpx, "post")
        self.call = self.post.start()
        self.addCleanup(self.post.stop)

    def submit(self, **changes):
        page = self.client.get("/signup/")
        self.assertContains(page, 'data-sitekey="widget-example"')
        self.assertNotContains(page, "secret-example")
        self.assertIn("https://challenges.cloudflare.com", page["Content-Security-Policy"])
        self.assertNotIn(
            "https://challenges.cloudflare.com",
            self.client.get("/privacy/")["Content-Security-Policy"],
        )
        cdata = re.search(r'data-cdata="([^"]+)"', page.content.decode())[1]
        result = {
            "success": True,
            "action": "signup",
            "cdata": cdata,
            "hostname": "testserver",
        } | changes
        self.call.return_value = httpx.Response(
            200, json=result, request=httpx.Request("POST", captcha.VERIFY_URL)
        )
        self.payload = FORM | {
            "captcha_ticket": ticket(page),
            "cf-turnstile-response": "example-token",
        }
        return self.client.post("/signup/", self.payload)

    def test_success_replay_and_no_account_data_sent(self):
        self.assertEqual(self.submit().status_code, 302)
        self.call.assert_called_once_with(
            captcha.VERIFY_URL,
            data={"secret": "secret-example", "response": "example-token"},
            timeout=5,
        )
        self.assertTrue(get_user_model().objects.filter(username=FORM["username"]).exists())

    def test_bad_provider_response_wrong_hostname_action_and_binding(self):
        for change in (
            {"success": False},
            {"hostname": "other.example"},
            {"action": "signin"},
            {"cdata": "wrong"},
        ):
            self.assertContains(self.submit(**change), captcha.RETRY)
        self.assertContains(self.client.post("/signup/", self.payload), captcha.RETRY)
        self.assertEqual(self.call.call_count, 4)
        self.assertFalse(Client.objects.exists())

    def test_no_local_fallback(self):
        page = self.client.get("/signup/")
        self.assertNotContains(page, "captcha_code")
        self.assertEqual(self.client.post("/captcha/signup/refresh/").status_code, 404)
        self.assertContains(
            self.client.post(
                "/signup/", FORM | {"captcha_ticket": ticket(page), "captcha_code": "000000"}
            ),
            "Please complete",
        )
        self.call.assert_not_called()
        self.call.side_effect = httpx.TimeoutException("unavailable")
        self.assertContains(self.submit(), "Security check unavailable")
        self.assertFalse(Client.objects.exists())
