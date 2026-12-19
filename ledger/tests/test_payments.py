import hmac
import json
import time
from types import SimpleNamespace
from unittest.mock import patch

from django.test import override_settings

from ledger.models import Payment, PaymentEvent, Plan

from .base import LedgerCase


@override_settings(STRIPE_SECRET_KEY="test", STRIPE_WEBHOOK_SECRET="signature-test")
class CheckoutTests(LedgerCase):
    def setUp(self):
        self.client.force_login(self.user)
        self.plan = Plan.objects.create(name="Studio", price="30.50")
        self.url = f"/checkout/{self.plan.pk}/"
        self.payment = Payment.objects.create(
            client=self.team, plan=self.plan, amount="30.50", stripe_id="cs_test"
        )

    def event(self, kind="checkout.session.completed", event_id="evt_a", **overrides):
        obj = {
            "id": "cs_test",
            "metadata": {"payment": str(self.payment.pk)},
            "payment_status": "paid",
            "amount_total": 3050,
            "currency": "inr",
            **overrides,
        }
        data = json.dumps(
            {"object": "event", "id": event_id, "type": kind, "data": {"object": obj}}
        )
        stamp = int(time.time())
        signature = hmac.digest(b"signature-test", f"{stamp}.{data}".encode(), "sha256").hex()
        return self.client.post(
            "/stripe/webhook/",
            data,
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE=f"t={stamp},v1={signature}",
        )

    @patch("ledger.payments.stripe.checkout.Session.create")
    def test_checkout_uses_database_price(self, create):
        create.return_value = SimpleNamespace(
            id="cs_new", url="https://checkout.stripe.com/example"
        )
        response = self.client.post(self.url, {"amount": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            create.call_args.kwargs["line_items"][0]["price_data"]["unit_amount"], 3050
        )
        self.assertEqual(Payment.objects.get(stripe_id="cs_new").status, "pending")
        self.team.refresh_from_db()
        self.assertIsNone(self.team.plan)

    def test_signature_and_amount_validation(self):
        self.assertEqual(
            self.client.post(
                "/stripe/webhook/", b"{}", content_type="application/json"
            ).status_code,
            400,
        )
        for fields in [{"amount_total": 1}, {"currency": "usd"}, {"id": "wrong"}]:
            self.assertEqual(self.event(**fields).status_code, 400)
        self.assertEqual(self.event(payment_status="unpaid").status_code, 200)
        self.assertFalse(PaymentEvent.objects.exists())
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")

    def test_signed_events_are_idempotent(self):
        for _ in range(2):
            self.assertEqual(self.event().status_code, 200)
        self.assertEqual(PaymentEvent.objects.count(), 1)
        self.event("checkout.session.expired", "evt_late")
        self.payment.refresh_from_db()
        self.team.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")
        self.assertEqual(self.team.plan, self.plan)

    def test_failure_is_visible(self):
        self.assertEqual(self.event("payment_intent.payment_failed", id="pi_test").status_code, 200)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "failed")
        self.assertEqual(PaymentEvent.objects.get().kind, "payment_intent.payment_failed")

    @override_settings(STRIPE_WEBHOOK_SECRET="")
    def test_unconfigured_checkout_is_disabled(self):
        self.assertEqual(self.client.post(self.url).status_code, 503)
