from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

import stripe
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client as Browser
from django.test import TestCase, override_settings
from fastapi.testclient import TestClient

from config.asgi import app
from ledger import payments
from ledger.models import Client, Payment, Plan

FORM = {
    "username": "new-owner",
    "email": "owner@example.test",
    "business": "Aster Studio",
    "currency": "USD",
    "password1": "Berries&Plums981",
    "password2": "Berries&Plums981",
}


@override_settings(STRIPE_SECRET_KEY="", STRIPE_WEBHOOK_SECRET="")
class SignupTests(TestCase):
    def test_link_validation_and_no_partial_account(self):
        self.assertContains(self.client.get("/login/"), 'href="/signup/"')
        self.assertContains(self.client.get("/signup/"), "No plans are available")
        for data in [
            {"business": " "},
            {"currency": "BAD"},
            {"email": "bad"},
            {"password2": "different"},
            {"password1": "password", "password2": "password"},
        ]:
            result = self.client.post("/signup/", FORM | data)
            self.assertTrue(result.context["form"].errors)
            self.assertNotContains(result, FORM["password1"])
        self.assertFalse(get_user_model().objects.exists())
        self.assertFalse(Client.objects.exists())
        self.assertEqual(Browser(enforce_csrf_checks=True).post("/signup/", FORM).status_code, 403)

    def test_signup_clears_demo_and_preserves_only_new_account_details(self):
        session = self.client.session
        session["demo_id"] = 999
        session["thread"] = {"client": 999}
        session.set_expiry(300)
        session.save()
        response = self.client.post(
            "/signup/", FORM | {"is_staff": True, "requires_purchase": False, "plan": 1}
        )
        self.assertRedirects(response, "/purchase/")
        team = Client.objects.get()
        self.assertEqual((team.name, team.currency), ("Aster Studio", "USD"))
        self.assertEqual(team.owner.email, FORM["email"])
        self.assertTrue(team.owner.check_password(FORM["password1"]))
        self.assertFalse(team.owner.is_staff)
        self.assertTrue(team.requires_purchase)
        self.assertIsNone(team.plan)
        self.assertNotIn("demo_id", self.client.session)
        self.assertNotIn("thread", self.client.session)
        self.assertGreater(self.client.session.get_expiry_age(), 1800)
        self.client.logout()
        self.assertTrue(self.client.post("/signup/", FORM).context["form"].errors)
        self.assertEqual(Client.objects.count(), 1)
        self.assertTrue(self.client.login(username=FORM["username"], password=FORM["password1"]))
        self.assertRedirects(self.client.get("/"), "/purchase/")

    def test_requires_purchase_blocks_books_and_unconfigured_checkout(self):
        plan = Plan.objects.create(name="Starter", price=499)
        self.client.post("/signup/", FORM)
        response = self.client.get("/purchase/")
        self.assertContains(response, "Checkout is currently unavailable")
        self.assertContains(response, "disabled")
        for url in ["/chat/", "/upload/", f"/checkout/{plan.pk}/"]:
            self.assertEqual(self.client.post(url).status_code, 403)
        for url in ["/reports/2025/balance/", "/samples/csv/", "/imports/"]:
            self.assertEqual(self.client.get(url).status_code, 302)
        self.client.post("/purchase/", {"plan": plan.pk, "quote": "INR 499.00"})
        self.assertFalse(Payment.objects.exists())
        self.assertFalse(Client.objects.get().available)
        api = TestClient(app)
        cookie = settings.SESSION_COOKIE_NAME
        api.cookies.set(cookie, self.client.cookies[cookie].value)
        self.assertEqual(api.get("/api/ledger/").status_code, 403)

    def test_seeding_respects_admin_changes_and_excludes_test_products_in_live_mode(self):
        call_command("seed_test_plans", stdout=StringIO())
        self.assertEqual(Plan.objects.filter(test_only=True).count(), 3)
        Plan.objects.filter(name="Starter (Test)").update(price=123, active=False)
        call_command("seed_test_plans", stdout=StringIO())
        self.assertEqual(Plan.objects.count(), 3)
        self.assertEqual(Plan.objects.get(name="Starter (Test)").price, 123)
        self.assertEqual(payments.offered_plans().count(), 2)
        with override_settings(
            STRIPE_SECRET_KEY="sk_live_fixture", STRIPE_WEBHOOK_SECRET="fixture"
        ):
            self.assertFalse(payments.offered_plans().exists())
            self.client.post("/signup/", FORM)
            plan = Plan.objects.get(name="Business (Test)")
            self.client.post("/purchase/", {"plan": plan.pk, "quote": "INR 1999.00"})
            self.assertFalse(Payment.objects.exists())


@override_settings(STRIPE_SECRET_KEY="sk_test_fixture", STRIPE_WEBHOOK_SECRET="fixture")
class FirstPurchaseTests(TestCase):
    def setUp(self):
        self.plan = Plan.objects.create(name="Starter", price=499, test_only=True)
        self.request = {"plan": self.plan.pk, "quote": "INR 499.00"}
        self.client.post("/signup/", FORM)
        self.team = Client.objects.get()
        self.url = "https://checkout.stripe.com/example"
        mock = patch(
            "ledger.payments.stripe.checkout.Session.create",
            return_value=SimpleNamespace(id="cs_1", url=self.url),
        )
        self.start = mock.start()
        self.addCleanup(mock.stop)

    def checkout(self):
        result = self.client.post(
            "/purchase/", self.request | {"amount": "0.01", "currency": "USD"}
        )
        self.assertRedirects(result, self.url, fetch_redirect_response=False)
        return Payment.objects.get()

    def details(self, payment, **options):
        return (
            dict(
                metadata={"payment": str(payment.pk)},
                id="cs_1",
                url=self.url,
                status="open",
                payment_status="unpaid",
                amount_total=49900,
                currency="inr",
            )
            | options
        )

    def test_access_only_after_verified_payment_even_on_return(self):
        payment = self.checkout()
        params = self.start.call_args.kwargs
        self.assertEqual(params["line_items"][0]["price_data"]["unit_amount"], 49900)
        self.assertEqual(params["customer_email"], FORM["email"])
        self.assertTrue(
            params["success_url"].endswith(f"/purchase/?checkout=return&purchase={payment.pk}")
        )
        self.assertContains(
            self.client.get(f"/purchase/?checkout=return&purchase={payment.pk}"),
            "Awaiting payment confirmation",
        )
        self.assertRedirects(self.client.get("/"), "/purchase/")
        paid = self.details(payment, payment_status="paid", status="complete")
        event = dict(id="evt_1", type="checkout.session.completed", data={"object": paid})
        payments.record_event(event)
        payments.record_event(event)
        self.team.refresh_from_db()
        self.assertTrue(self.team.available)
        self.assertEqual(self.team.plan, self.plan)
        self.assertEqual(payment.paymentevent_set.count(), 1)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertRedirects(self.client.post("/purchase/", self.request), "/?section=billing")
        self.start.assert_called_once()

    def test_reject_inactive_changed_or_unavailable_plan(self):
        self.plan.active = False
        self.plan.save()
        self.client.post("/purchase/", self.request)
        self.plan.active = True
        self.plan.price = 700
        self.plan.save()
        self.assertContains(self.client.post("/purchase/", self.request), "plan has changed")
        self.client.post("/purchase/", dict(plan="x"))
        self.start.assert_not_called()
        self.assertFalse(Payment.objects.exists())

    def test_cancel_retry_and_async_pending_do_not_start_duplicate_checkout(self):
        payment = self.checkout()
        self.assertContains(
            self.client.get(f"/purchase/?checkout=cancel&purchase={payment.pk}"),
            "Checkout cancelled",
        )
        with patch(
            "ledger.payments.stripe.checkout.Session.retrieve", return_value=self.details(payment)
        ) as fetch:
            self.checkout()
            fetch.return_value = self.details(payment, status="complete")
            self.assertRedirects(
                self.client.post("/purchase/", self.request),
                f"/purchase/?checkout=return&purchase={payment.pk}",
            )
        self.start.assert_called_once()
        self.assertEqual(Payment.objects.count(), 1)

    def test_switching_plan_expires_previous_open_checkout(self):
        payment = self.checkout()
        other = Plan.objects.create(name="New plan", price=800)
        self.start.return_value = SimpleNamespace(id="cs_2", url=self.url)
        with (
            patch(
                "ledger.payments.stripe.checkout.Session.retrieve",
                return_value=self.details(payment),
            ),
            patch("ledger.payments.stripe.checkout.Session.expire") as expire,
        ):
            self.client.post("/purchase/", dict(plan=other.pk, quote="INR 800.00"))
            expire.assert_called_once_with("cs_1", api_key=settings.STRIPE_SECRET_KEY)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "expired")
        self.assertEqual(Payment.objects.get(status="pending").plan, other)

    def test_verified_recheck_and_cross_owner_isolation(self):
        payment = self.checkout()
        browser = Browser()
        other = get_user_model().objects.create_user("other")
        Client.objects.create(owner=other, name="A different business", requires_purchase=True)
        browser.force_login(other)
        self.assertEqual(browser.get(f"/billing/{payment.pk}/").status_code, 404)
        with patch("ledger.payments.stripe.checkout.Session.retrieve") as fetch:
            fetch.return_value = self.details(payment, payment_status="paid", amount_total=1)
            self.client.post("/purchase/", {"action": "check"})
            self.team.refresh_from_db()
            self.assertFalse(self.team.available)
            fetch.return_value = self.details(payment, payment_status="paid")
            self.client.post("/purchase/", {"action": "check"})
        self.team.refresh_from_db()
        self.assertTrue(self.team.available)
        self.assertEqual(self.client.get(f"/billing/{payment.pk}/").json()["status"], "paid")

    def test_checkout_failure_saved_and_late_success_respects_admin_deactivation(self):
        self.start.side_effect = stripe.StripeError("Provider unavailable")
        self.assertContains(self.client.post("/purchase/", self.request), "could not open checkout")
        payment = Payment.objects.get()
        self.assertEqual(payment.status, "failed")
        self.assertTrue(self.team.requires_purchase)
        self.team.active = False
        self.team.save()
        payment.stripe_id = "cs_1"
        payment.save()
        payments.record_event(
            dict(
                id="evt_late",
                type="checkout.session.async_payment_succeeded",
                data={"object": self.details(payment, payment_status="paid")},
            )
        )
        self.team.refresh_from_db()
        self.assertFalse(self.team.available)
        self.assertEqual(self.client.get("/").status_code, 403)
