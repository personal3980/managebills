import hmac
import json
from io import StringIO
from unittest.mock import patch

import httpx
from django.core.management import call_command
from django.test import Client as Browser
from django.test import override_settings

from ledger import razorpay
from ledger.models import Payment, PaymentEvent, Plan

from .base import LedgerCase


def attempt(order="order_123", status="captured", **changes):
    return {
        "id": "pay_123",
        "order_id": order,
        "status": status,
        "amount": 3050,
        "currency": "INR",
    } | changes


def signature(value, key="key-secret"):
    return hmac.digest(key.encode(), value, "sha256").hex()


@override_settings(
    RAZORPAY_KEY_ID="rzp_test_demo",
    RAZORPAY_KEY_SECRET="key-secret",
    RAZORPAY_WEBHOOK_SECRET="webhook-secret",
)
class CheckoutTests(LedgerCase):
    def setUp(self):
        self.client.force_login(self.user)
        self.plan = Plan.objects.create(name="Studio", price="30.50")
        self.url = f"/checkout/{self.plan.pk}/"
        self.payment = Payment.objects.create(
            client=self.team,
            plan=self.plan,
            amount="30.50",
            razorpay_order_id="order_123",
            test_mode=True,
        )
        self.pay_url = f"/pay/{self.payment.pk}/"
        self.callback = {
            "razorpay_order_id": "order_123",
            "razorpay_payment_id": "pay_123",
            "razorpay_signature": signature(b"order_123|pay_123"),
        }

    def event(self, status="captured", event_id="evt1", **changes):
        payload = {
            "event": f"payment.{status}",
            "payload": {"payment": {"entity": attempt(status=status, **changes)}},
        }
        data = json.dumps(payload).encode()
        return self.client.post(
            "/razorpay/webhook/",
            data,
            content_type="application/json",
            HTTP_X_RAZORPAY_EVENT_ID=event_id,
            HTTP_X_RAZORPAY_SIGNATURE=signature(data, "webhook-secret"),
        )

    def test_sandbox_history_and_assigned_test_plan_are_hidden_outside_test_mode(self):
        self.plan.test_only = True
        self.plan.name = "Private sandbox plan"
        self.plan.save()
        self.team.plan = self.plan
        self.team.save()
        self.assertContains(self.client.get("/"), self.plan.name)
        for key in ("", "rzp_live_fixture"):
            with self.settings(RAZORPAY_KEY_ID=key):
                response = self.client.get("/")
                self.assertNotContains(response, self.plan.name)
                self.assertFalse(response.context["payments"].exists())
                self.assertEqual(self.client.get(f"/billing/{self.payment.pk}/").status_code, 404)
                self.assertEqual(self.client.get(self.pay_url).status_code, 404)

    @patch("ledger.razorpay.httpx.request")
    def test_checkout_uses_database_price_and_sends_only_public_key(self, request):
        self.payment.delete()

        def create(method, url, **kwargs):
            self.assertEqual((method, url), ("POST", "https://api.razorpay.com/v1/orders"))
            self.assertEqual(kwargs["auth"], ("rzp_test_demo", "key-secret"))
            fields = kwargs["json"]
            self.assertRegex(fields["receipt"], r"^mb-[0-9a-f]{16}-[0-9]+$")
            self.assertLessEqual(len(fields["receipt"]), 40)
            self.assertEqual((fields["amount"], fields["currency"]), (3050, "INR"))
            self.assertFalse(fields["partial_payment"])
            return httpx.Response(
                200, request=httpx.Request(method, url), json=fields | {"id": "order_456"}
            )

        request.side_effect = create
        response = self.client.post(self.url, {"amount": 1})
        payment = Payment.objects.get()
        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.razorpay_order_id, "order_456")
        page = self.client.get(response.json()["url"])
        self.assertContains(page, "rzp_test_demo")
        self.assertContains(page, "order_456")
        self.assertContains(page, "https://checkout.razorpay.com/v1/checkout.js")
        self.assertEqual(page["Cross-Origin-Opener-Policy"], "same-origin-allow-popups")
        self.assertEqual(self.client.get("/")["Cross-Origin-Opener-Policy"], "same-origin")
        self.assertNotContains(page, "key-secret")
        self.assertNotContains(page, "webhook-secret")
        self.team.refresh_from_db()
        self.assertIsNone(self.team.plan)

    def test_rejects_bad_webhooks(self):
        for body, sig in [
            (b"{}", ""),
            (b"{}", signature(b"{}")),
            (b"[", signature(b"[", "webhook-secret")),
        ]:
            self.assertEqual(
                self.client.post(
                    "/razorpay/webhook/",
                    body,
                    content_type="application/json",
                    HTTP_X_RAZORPAY_SIGNATURE=sig,
                ).status_code,
                400,
            )
        for changes in [{"amount": 1}, {"currency": "USD"}, {"id": "invalid"}, {"captured": False}]:
            self.assertEqual(self.event(**changes).status_code, 400)
        self.assertEqual(self.event(order="order_other").status_code, 200)
        self.assertFalse(PaymentEvent.objects.exists())

    def test_signed_events_idempotent_and_late_failure_keeps_access(self):
        for _ in range(2):
            self.assertEqual(self.event().status_code, 200)
        self.assertEqual(PaymentEvent.objects.count(), 1)
        self.event("failed", "late", id="pay_late")
        self.payment.refresh_from_db()
        self.team.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")
        self.assertEqual(self.payment.razorpay_payment_id, "pay_123")
        self.assertEqual(self.team.plan, self.plan)

    def test_failure_is_visible_and_later_capture_wins(self):
        self.event("failed", "evt0")
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "failed")
        self.assertEqual(PaymentEvent.objects.get().kind, "payment.failed")
        self.event(id="pay_retry")
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")

    @patch("ledger.razorpay.request")
    def test_signed_checkout_fetches_capture_instead_of_trusting_client(self, api):
        for change in (
            {"razorpay_signature": "wrong"},
            {"razorpay_order_id": "order_other"},
            {"razorpay_payment_id": "pay_other"},
        ):
            self.assertEqual(
                self.client.post(self.pay_url, self.callback | change).status_code, 400
            )
        api.assert_not_called()
        for change in ({"amount": 1}, {"currency": "USD"}, {"order_id": "order_other"}):
            api.return_value = attempt(**change)
            self.assertEqual(self.client.post(self.pay_url, self.callback).status_code, 400)
        api.return_value = attempt(status="authorized")
        self.client.post(self.pay_url, self.callback)
        api.assert_called_with("GET", "payments/pay_123")
        self.team.refresh_from_db()
        self.assertIsNone(self.team.plan)
        api.return_value = attempt()
        self.client.post(self.pay_url, self.callback)
        self.team.refresh_from_db()
        self.assertEqual(self.team.plan, self.plan)

    @patch("ledger.razorpay.request", side_effect=razorpay.GatewayError)
    def test_provider_outage_and_csrf(self, api):
        browser = Browser(enforce_csrf_checks=True)
        browser.force_login(self.user)
        self.assertEqual(browser.post(self.pay_url, self.callback).status_code, 403)
        api.assert_not_called()
        self.assertContains(
            self.client.post(self.pay_url, self.callback), "Check its status", status_code=502
        )
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")

    @patch("ledger.razorpay.request")
    def test_reconcile_skips_legacy_and_other_modes(self, api):
        Payment.objects.create(
            client=self.team, plan=self.plan, amount=30, legacy_reference="previous"
        )
        Payment.objects.create(
            client=self.team, plan=self.plan, amount=30, razorpay_order_id="order_live"
        )
        api.return_value = {"items": [attempt()]}
        call_command("reconcile_payments", stdout=StringIO())
        api.assert_called_once_with("GET", "orders/order_123/payments")
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")

    @override_settings(RAZORPAY_KEY_SECRET="")
    def test_unconfigured_checkout_is_disabled(self):
        self.assertEqual(self.client.post(self.url).status_code, 503)

    @override_settings(RAZORPAY_WEBHOOK_SECRET="")
    def test_missing_webhook_secret_fails_closed(self):
        self.assertEqual(self.event().status_code, 503)
        self.assertFalse(PaymentEvent.objects.exists())

    @override_settings(RAZORPAY_KEY_ID="rzp_live_example")
    def test_never_accepts_test_order_in_live_mode(self):
        self.assertEqual(self.client.get(self.pay_url).status_code, 404)
        self.event()
        self.assertFalse(PaymentEvent.objects.exists())

    @patch("ledger.razorpay.httpx.request")
    def test_network_error_and_inconsistent_order_are_rejected(self, request):
        request.side_effect = httpx.TimeoutException("timeout")
        with self.assertRaises(razorpay.GatewayError):
            razorpay.attempts(self.payment.razorpay_order_id)
        request.side_effect = None
        request.return_value = httpx.Response(
            200,
            request=httpx.Request("POST", "https://api.razorpay.com/v1/orders"),
            json={
                "id": "order_123",
                "amount": 1,
                "receipt": f"mb-{self.team.namespace.hex[:16]}-{self.payment.pk}",
                "currency": "INR",
            },
        )
        self.payment.refresh_from_db()
        with self.assertRaises(razorpay.GatewayError):
            razorpay.create_order(self.payment)

    def test_unknown_webhook_never_grants_access(self):
        self.assertEqual(self.event(order="order_unknown").status_code, 200)
        self.assertFalse(PaymentEvent.objects.exists())
        self.assertIsNone(self.team.plan_id)
