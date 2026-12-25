from io import StringIO
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client as Browser
from django.test import TestCase, override_settings
from fastapi.testclient import TestClient

from config.asgi import app
from ledger import approvals, payments, razorpay
from ledger.models import Client, Payment, Plan

from .base import post_with_captcha

FORM = {
    "username": "new-owner",
    "email": "owner@example.test",
    "business": "Aster Studio",
    "currency": "USD",
    "password1": "Berries&Plums981",
    "password2": "Berries&Plums981",
}


@override_settings(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET="", RAZORPAY_WEBHOOK_SECRET="")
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
            result = post_with_captcha(self.client, "/signup/", FORM | data)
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
        response = post_with_captcha(
            self.client,
            "/signup/",
            FORM | {"is_staff": True, "requires_purchase": False, "plan": 1},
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
        self.assertTrue(post_with_captcha(self.client, "/signup/", FORM).context["form"].errors)
        self.assertEqual(Client.objects.count(), 1)
        self.assertTrue(self.client.login(username=FORM["username"], password=FORM["password1"]))
        self.assertRedirects(self.client.get("/"), "/purchase/")

    def test_requires_purchase_blocks_books_and_unconfigured_checkout(self):
        plan = Plan.objects.create(name="Starter", price=499)
        post_with_captcha(self.client, "/signup/", FORM)
        response = self.client.get("/purchase/")
        self.assertContains(response, "Checkout is currently unavailable")
        self.assertContains(response, "Request admin approval")
        self.assertNotContains(response, 'name="plan"')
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
        self.assertFalse(payments.offered_plans().exists())
        self.assertEqual(payments.offered_plans(demo=True).count(), 2)
        self.assertNotContains(self.client.get("/signup/"), "Business (Test)")
        with override_settings(RAZORPAY_KEY_ID="rzp_test_fixture", RAZORPAY_KEY_SECRET="fixture"):
            self.assertEqual(payments.offered_plans().count(), 2)
        with override_settings(RAZORPAY_KEY_ID="rzp_live_fixture", RAZORPAY_KEY_SECRET="fixture"):
            self.assertFalse(payments.offered_plans().exists())
            post_with_captcha(self.client, "/signup/", FORM)
            plan = Plan.objects.get(name="Business (Test)")
            self.client.post("/purchase/", {"plan": plan.pk, "quote": "INR 1999.00"})
            self.assertFalse(Payment.objects.exists())


@override_settings(RAZORPAY_KEY_ID="rzp_test_fixture", RAZORPAY_KEY_SECRET="fixture")
class FirstPurchaseTests(TestCase):
    def setUp(self):
        self.plan = Plan.objects.create(name="Starter", price=499, test_only=True)
        self.request = {"plan": self.plan.pk, "quote": "INR 499.00"}
        post_with_captcha(self.client, "/signup/", FORM)
        self.team = Client.objects.get()
        approvals.submit(self.team, self.team.owner)
        reviewer = get_user_model().objects.create_superuser("approver")
        approvals.decide(approvals.current(self.team), reviewer, "approved")
        mock = patch("ledger.razorpay.create_order", return_value="order_1")
        self.start = mock.start()
        self.addCleanup(mock.stop)

    def checkout(self):
        result = self.client.post(
            "/purchase/", self.request | {"amount": "0.01", "currency": "USD"}
        )
        purchase = Payment.objects.get()
        self.assertRedirects(result, f"/pay/{purchase.pk}/")
        return purchase

    def details(self, **changes):
        return (
            dict(
                order_id="order_1", id="pay_first", status="captured", amount=49900, currency="INR"
            )
            | changes
        )

    def test_access_only_after_verified_payment_even_on_return(self):
        self.assertContains(self.client.get("/purchase/"), 'href="/terms/"')
        payment = self.checkout()
        page = self.client.get(f"/pay/{payment.pk}/")
        self.assertContains(page, 'href="/terms/"')
        self.assertEqual(page.context["options"]["amount"], 49900)
        self.assertEqual(page.context["options"]["prefill"]["email"], FORM["email"])
        self.assertContains(
            self.client.get(f"/purchase/?checkout=return&purchase={payment.pk}"),
            "Awaiting payment confirmation",
        )
        self.assertRedirects(self.client.get("/"), "/purchase/")
        payments.record_event(payment, self.details())
        payments.record_event(payment, self.details())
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

    @patch("ledger.razorpay.attempts", return_value=[])
    def test_cancel_retry_and_pending_capture_do_not_create_duplicates(self, attempts):
        payment = self.checkout()
        self.assertContains(
            self.client.get(f"/purchase/?checkout=cancel&purchase={payment.pk}"),
            "Checkout cancelled",
        )
        self.checkout()
        attempts.return_value = [self.details(status="authorized")]
        self.assertRedirects(
            self.client.post("/purchase/", self.request),
            f"/pay/{payment.pk}/",
            fetch_redirect_response=False,
        )
        self.assertContains(self.client.get("/purchase/"), "Waiting for capture")
        self.start.assert_called_once()
        self.assertEqual(Payment.objects.count(), 1)

    @patch("ledger.razorpay.attempts", return_value=[])
    def test_switching_plan_supersedes_previous_open_checkout(self, attempts):
        payment = self.checkout()
        other = Plan.objects.create(name="New plan", price=800)
        self.start.return_value = "order_2"
        self.client.post("/purchase/", dict(plan=other.pk, quote="INR 800.00"))
        payment.refresh_from_db()
        self.assertEqual(payment.status, "superseded")
        self.assertRedirects(self.client.get(f"/pay/{payment.pk}/"), "/purchase/")
        self.assertEqual(Payment.objects.get(status="pending").plan, other)

    def test_verified_recheck_and_cross_owner_isolation(self):
        payment = self.checkout()
        browser = Browser()
        other = get_user_model().objects.create_user("other")
        Client.objects.create(owner=other, name="A different business", requires_purchase=True)
        browser.force_login(other)
        self.assertEqual(browser.get(f"/billing/{payment.pk}/").status_code, 404)
        self.assertEqual(browser.get(f"/pay/{payment.pk}/").status_code, 404)
        self.assertEqual(browser.post(f"/pay/{payment.pk}/", {"action": "check"}).status_code, 404)
        with patch("ledger.razorpay.attempts") as fetch:
            fetch.return_value = [self.details(amount=1)]
            self.client.post("/purchase/", {"action": "check"})
            self.team.refresh_from_db()
            self.assertFalse(self.team.available)
            fetch.return_value = [self.details()]
            self.client.post("/purchase/", {"action": "check"})
        self.team.refresh_from_db()
        self.assertTrue(self.team.available)
        self.assertEqual(self.client.get(f"/billing/{payment.pk}/").json()["status"], "paid")

    def test_checkout_failure_saved_and_late_success_respects_admin_deactivation(self):
        self.start.side_effect = razorpay.GatewayError()
        self.assertContains(self.client.post("/purchase/", self.request), "could not open checkout")
        payment = Payment.objects.get()
        self.assertEqual(payment.status, "failed")
        self.assertTrue(self.team.requires_purchase)
        self.team.active = False
        self.team.save()
        payment.razorpay_order_id = "order_1"
        payment.save()
        payments.record_event(payment, self.details())
        self.team.refresh_from_db()
        self.assertFalse(self.team.available)
        self.assertEqual(self.client.get("/").status_code, 403)
