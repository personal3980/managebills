import base64
import json
import os
import re
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from cryptography.exceptions import InvalidTag
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from ledger import payments, reader, verification
from ledger.models import Client, EmailChallenge, Payment, Plan, SecurityCounter
from ledger.secure_files import convert
from ledger.security import consume
from ledger.services import demo, demo_budget, imports, jobs

from .base import LedgerCase, audio_fixture, post_with_captcha
from .test_onboarding import FORM
from .test_payments import attempt, signature


class AdminSecurity(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_superuser(
            "private-admin", password="test-administrator-password"
        )
        self.login = {
            "username": self.staff.username,
            "password": "test-administrator-password",
            "next": "/admin/",
        }

    def test_admin_password_alone_cannot_unlock_admin(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        self.client.logout()
        device = TOTPDevice.objects.create(user=self.staff, name="phone")
        self.assertContains(
            post_with_captcha(self.client, "/admin/login/", self.login), "otp_token"
        )
        token = f"{totp(device.bin_key):06d}"
        response = post_with_captcha(
            self.client,
            "/admin/login/",
            self.login | {"otp_token": token, "otp_device": device.persistent_id},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/admin/").status_code, 200)
        self.client.logout()
        self.assertEqual(
            post_with_captcha(
                self.client, "/admin/login/", self.login | {"otp_token": token}
            ).status_code,
            200,
        )

    def test_enroll_from_private_terminal(self):
        from io import StringIO

        from django.core.management import call_command
        from django.core.management.base import CommandError

        from ledger.management.commands import enroll_admin_mfa

        def answer(prompt):
            if "password" in prompt:
                return self.login["password"]
            return f"{totp(TOTPDevice.objects.get().bin_key):06d}"

        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdout.isatty", return_value=True),
            patch.object(enroll_admin_mfa, "getpass", side_effect=answer),
        ):
            call_command("enroll_admin_mfa", self.staff.username, stdout=StringIO())
            self.assertTrue(TOTPDevice.objects.get().confirmed)
            with self.assertRaises(CommandError):
                call_command("enroll_admin_mfa", self.staff.username, stdout=StringIO())

    def test_read_only_staff_cannot_toggle(self):
        site = admin.site._registry[Client]
        req = RequestFactory().get("/")
        req.user = SimpleNamespace(has_perm=lambda perm: perm == "ledger.view_client")
        self.assertNotIn("activate", site.get_actions(req))
        self.assertNotIn("deactivate", site.get_actions(req))
        with self.assertRaises(PermissionDenied):
            site.deactivate(req, Client.objects.all())

    def test_throttle_is_shared_across_login_pages(self):
        for i in range(10):
            self.assertTrue(consume("test", 10, 600))
        self.assertFalse(consume("test", 10, 600))
        for i in range(10):
            self.assertEqual(self.client.post("/login/", {"username": "sample"}).status_code, 200)
        self.assertEqual(self.client.post("/admin/login/", {"username": "SAMPLE"}).status_code, 429)

    @override_settings(
        VERIFY_EMAIL=True,
        DEFAULT_FROM_EMAIL="service@example.test",
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    )
    def test_verify_email_before_checkout_and_expire_code(self):
        self.assertRedirects(post_with_captcha(self.client, "/signup/", FORM), "/verify-email/")
        self.assertRedirects(self.client.get("/purchase/"), "/verify-email/")
        code = re.search(r"\d{6}", mail.outbox[-1].body)[0]
        self.assertNotEqual(EmailChallenge.objects.get().digest, code)
        EmailChallenge.objects.update(expires=timezone.now() - timedelta(seconds=1))
        self.assertContains(self.client.post("/verify-email/", {"code": code}), "expired")
        self.client.post("/verify-email/", {"resend": "1"})
        code = re.search(r"\d{6}", mail.outbox[-1].body)[0]
        self.assertRedirects(self.client.post("/verify-email/", {"code": code}), "/purchase/")
        self.assertTrue(
            verification.verified(get_user_model().objects.get(username=FORM["username"]))
        )
        self.assertFalse(EmailChallenge.objects.get().digest)

    def test_headers_and_fresh_nonces(self):
        response = self.client.get("/login/")
        policy = response["Content-Security-Policy"]
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotIn("unsafe-inline", policy.split("script-src")[1].split(";")[0])
        self.assertNotEqual(policy, self.client.get("/login/")["Content-Security-Policy"])
        self.assertContains(self.client.get("/privacy/"), "OpenAI")


class LimitTests(LedgerCase):
    def test_idle_session(self):
        self.client.force_login(self.user)
        session = self.client.session
        session["seen"] = int(time.time()) - 1900
        session.save()
        self.assertRedirects(self.client.get("/"), "/login/")

    @override_settings(GLOBAL_AI_CENTS=1)
    def test_server_cap_covers_paid_and_anonymous_together(self):
        send = Mock(return_value=SimpleNamespace(usage=None))
        demo_budget.request(self.team, demo_budget.CENT, send, lambda x: 0)
        with self.assertRaises(demo_budget.BudgetError):
            demo_budget.request(demo.create_demo(), 1, send, lambda x: 0)
        send.assert_called_once()

    @override_settings(DEMO_NETWORK_CENTS=1)
    def test_new_browser_does_not_refresh_network_budget(self):
        send = Mock(return_value=SimpleNamespace(usage=None))
        for number in range(2):
            client = demo.create_demo(network_hash="same-network")
            if number:
                with self.assertRaises(demo_budget.BudgetError):
                    demo_budget.request(client, 1, send, lambda x: 0)
            else:
                demo_budget.request(client, demo_budget.CENT, send, lambda x: 0)
        send.assert_called_once()

    def test_plan_limits_are_atomic(self):
        self.team.plan = Plan.objects.create(
            name="Limited", price=10, daily_ai_cents=1, monthly_ai_cents=0
        )
        send = Mock()
        with self.assertRaises(demo_budget.BudgetError):
            demo_budget.request(self.team, 1, send, lambda x: 0)
        send.assert_not_called()
        self.assertFalse(SecurityCounter.objects.exists())

    def test_sync_upload_also_requires_slot(self):
        with (
            patch.object(jobs, "slots") as slots,
            patch.object(imports, "read_file", return_value=(b"", "")),
        ):
            slots.acquire.return_value = False
            with self.assertRaises(imports.ImportIssue):
                jobs.start(self.team, None, False)


@override_settings(
    RAZORPAY_KEY_ID="rzp_test_example",
    RAZORPAY_KEY_SECRET="fixture",
    RAZORPAY_WEBHOOK_SECRET="hook",
)
class EntitlementTests(LedgerCase):
    def setUp(self):
        self.client.force_login(self.user)
        self.plan = Plan.objects.create(name="Studio", price="30.50", test_only=True)
        self.payment = Payment.objects.create(
            client=self.team,
            plan=self.plan,
            amount=self.plan.price,
            currency="INR",
            test_mode=True,
            razorpay_order_id="order_123",
        )
        self.payment.refresh_from_db()
        payments.record_event(self.payment, attempt())

    def test_paid_sandbox_only_valid_in_sandbox(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        with self.settings(RAZORPAY_KEY_ID="rzp_live_example"):
            self.assertRedirects(self.client.get("/"), "/purchase/")
            self.assertEqual(self.client.post("/chat/", {"question": "Balance?"}).status_code, 403)

    def event(self, kind, payload, provider):
        body = json.dumps({"event": kind, "payload": payload}).encode()
        with patch("ledger.razorpay.request", return_value=provider):
            r = self.client.post(
                "/razorpay/webhook/",
                body,
                content_type="application/json",
                HTTP_X_RAZORPAY_SIGNATURE=signature(body, "hook"),
            )
        self.assertEqual(r.status_code, 200)
        self.team.refresh_from_db()
        self.payment.refresh_from_db()

    def test_refunds_are_monotone_and_late_capture_cannot_restore_access(self):
        payload = {"refund": {"entity": {"payment_id": "pay_123"}}}
        self.event("refund.processed", payload, attempt(amount_refunded=200))
        self.assertEqual(self.payment.refunded_cents, 200)
        self.assertTrue(self.team.available)
        self.event("refund.processed", payload, attempt(status="refunded", amount_refunded=3050))
        self.assertFalse(self.team.available)
        payments.record_event(self.payment, attempt(), "late")
        self.team.refresh_from_db()
        self.assertFalse(self.team.available)

    def test_lost_chargeback_remains_inactive_on_replay(self):
        entity = {"payment_id": "pay_123", "id": "disp_123"}
        payload = {"dispute": {"entity": entity}}
        self.event("payment.dispute.lost", payload, entity | {"status": "lost"})
        self.event("payment.dispute.created", payload, entity | {"status": "open"})
        self.assertFalse(self.team.available)
        self.assertEqual(self.payment.status, "lost")

    def test_dispute_freezes_then_won_restores_access(self):
        entity = {"payment_id": "pay_123", "id": "disp_123"}
        payload = {"dispute": {"entity": entity}}
        self.event("payment.dispute.created", payload, entity | {"status": "open"})
        self.assertFalse(self.team.available)
        self.event("payment.dispute.won", payload, entity | {"status": "won"})
        self.assertTrue(self.team.available)


class FileSecurity(SimpleTestCase):
    def test_tamper_detection(self):
        with tempfile.TemporaryDirectory() as root:
            plain, enc, check = [Path(root) / name for name in ("source", "encrypted", "restored")]
            plain.write_bytes(b"confidential data")
            key = base64.urlsafe_b64encode(os.urandom(32))
            convert(plain, enc, key)
            self.assertNotIn(plain.read_bytes(), enc.read_bytes())
            convert(enc, check, key, decrypt=True)
            self.assertEqual(plain.read_bytes(), check.read_bytes())
            check.unlink()
            enc.write_bytes(enc.read_bytes()[:-2] + b"xx")
            with self.assertRaises(InvalidTag):
                convert(enc, check, key, decrypt=True)
            self.assertFalse(check.exists())

    def test_real_audio_length(self):
        reader.check_audio(audio_fixture())
        with self.assertRaises(reader.InvalidFile):
            reader.check_audio(audio_fixture(48))

    @override_settings(SCANNER_HOST="local")
    def test_scan_failure_stops_before_processing(self):
        with patch("ledger.reader.socket.create_connection", side_effect=OSError):
            with self.assertRaises(reader.InvalidFile):
                reader.read(b"file", ".txt")

    def test_only_encrypted_backups_archived_once(self):
        from ledger.management.commands.archive_backups import archive

        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            (folder / "omit.sql").write_text("private")
            (folder / "save.sql.enc").write_bytes(b"encrypted")
            storage = Mock()
            archive(folder, "example", storage)
            archive(folder, "example", storage)
            storage.upload_file.assert_called_once()
            self.assertEqual(storage.upload_file.call_args.args[2], "managebills/save.sql.enc")
