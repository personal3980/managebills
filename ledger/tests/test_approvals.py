from decimal import Decimal
from unittest.mock import patch

from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission, User
from django.core.exceptions import PermissionDenied
from django.test import Client as Browser
from django.test import TestCase, override_settings
from django.urls import reverse
from django_otp.plugins.otp_totp.models import TOTPDevice

from ledger import approvals, payments, razorpay
from ledger.models import Client, Payment, Plan, PurchaseRequest

from .base import post_with_captcha
from .test_onboarding import FORM
from .test_payments import attempt


@override_settings(
    RAZORPAY_KEY_ID="rzp_test_approval", RAZORPAY_KEY_SECRET="fixture", VERIFY_EMAIL=False
)
class PurchaseApprovalTests(TestCase):
    def setUp(self):
        self.plan = Plan.objects.create(name="Studio", price=Decimal("30.50"), test_only=True)
        self.order = {"plan": self.plan.pk, "quote": "INR 30.50"}
        self.assertRedirects(post_with_captcha(self.client, "/signup/", FORM), "/purchase/")
        self.team = Client.objects.get()
        self.admin = User.objects.create_superuser("ops")
        self.staff = self.staff_browser(self.admin)

    def staff_browser(self, user):
        device = TOTPDevice.objects.create(user=user, name="phone")
        browser = Browser()
        browser.force_login(user)
        session = browser.session
        session["otp_device_id"] = device.persistent_id
        session.save()
        return browser

    def submit(self):
        self.assertRedirects(
            self.client.post("/purchase/", {"action": "request_approval"}), "/purchase/"
        )
        return approvals.current(self.team)

    def detail(self, item):
        return reverse("admin:ledger_purchaserequest_change", args=[item.pk])

    @patch("ledger.razorpay.create_order", return_value="order_123")
    def test_request_then_approval_then_verified_payment(self, gateway):
        page = self.client.get("/purchase/")
        self.assertContains(page, "Request admin approval")
        self.assertContains(page, 'href="/terms/"')
        self.assertNotContains(page, 'name="plan"')
        self.assertEqual(self.client.post("/purchase/", self.order).status_code, 403)
        item = self.submit()
        self.assertEqual(item, self.submit())
        self.assertEqual(PurchaseRequest.objects.count(), 1)
        self.assertContains(self.client.get("/purchase/"), "Awaiting admin approval")
        self.assertRedirects(self.client.get("/"), "/purchase/")
        self.assertEqual(self.client.post("/purchase/", self.order).status_code, 403)
        self.assertEqual(self.client.post(f"/checkout/{self.plan.pk}/").status_code, 403)
        with self.assertRaisesRegex(ValueError, "approval"):
            payments.start_order(self.team, self.plan, first_purchase=True)
        gateway.assert_not_called()
        self.assertFalse(Payment.objects.exists())
        self.assertContains(self.staff.get("/admin/"), "1 purchase request awaiting approval")
        queue = reverse("admin:ledger_purchaserequest_changelist")
        self.assertContains(self.staff.get(queue + "?status__exact=pending"), self.team.name)
        detail = self.detail(item)
        self.assertContains(self.staff.get(detail), "Approve purchase")
        self.assertRedirects(self.staff.post(detail, {"decision": "approved"}), queue)
        item.refresh_from_db()
        self.assertEqual(item.reviewed_by, self.admin.username)
        self.assertIsNotNone(item.reviewed_at)
        self.assertTrue(LogEntry.objects.filter(user=self.admin, object_id=str(item.pk)).exists())
        self.assertEqual(self.staff.post(detail, {"decision": "declined"}).status_code, 400)
        self.assertContains(self.client.get("/purchase/"), "Purchase approved")
        self.assertRedirects(self.client.get("/"), "/purchase/")
        self.assertFalse(Payment.objects.exists())
        result = self.client.post("/purchase/", self.order)
        payment = Payment.objects.get()
        self.assertRedirects(result, f"/pay/{payment.pk}/")
        gateway.assert_called_once()
        payments.record_event(payment, attempt(status="authorized"))
        self.assertRedirects(self.client.get("/"), "/purchase/")
        payments.record_event(payment, attempt())
        self.assertContains(self.client.get("/"), 'id="workspace"')
        self.assertRedirects(self.client.get("/purchase/"), "/?section=billing")

    def test_decline_can_be_resubmitted_but_old_decision_cannot_change(self):
        item = self.submit()
        url = self.detail(item)
        self.assertEqual(self.staff.post(url, {"decision": "paid"}).status_code, 400)
        self.staff.post(url, {"decision": "declined"})
        self.assertContains(self.client.get("/purchase/"), "Request declined")
        self.assertEqual(self.client.post("/purchase/", self.order).status_code, 403)
        self.assertNotEqual(self.submit().pk, item.pk)
        self.assertEqual(self.staff.post(url, {"decision": "approved"}).status_code, 400)
        self.assertFalse(approvals.approved(self.team))

    def test_permissions_csrf_and_owner_isolation(self):
        browser = Browser(enforce_csrf_checks=True)
        browser.force_login(self.team.owner)
        self.assertEqual(
            browser.post("/purchase/", {"action": "request_approval"}).status_code, 403
        )
        item = self.submit()
        path = self.detail(item)
        visitor = User.objects.create_user("auditor", is_staff=True)
        visitor.user_permissions.add(Permission.objects.get(codename="view_purchaserequest"))
        reader = self.staff_browser(visitor)
        self.assertNotContains(reader.get(path), "Approve purchase")
        self.assertEqual(reader.post(path, {"decision": "approved"}).status_code, 403)
        anonymous_staff = Browser()
        anonymous_staff.force_login(self.admin)
        self.assertEqual(anonymous_staff.post(path, {"decision": "approved"}).status_code, 302)
        with self.assertRaises(PermissionDenied):
            approvals.submit(self.team, visitor)
        self.team.owner = visitor
        self.team.save()
        self.assertIsNone(approvals.current(self.team))
        self.assertEqual(self.staff.post(path, {"decision": "approved"}).status_code, 400)
        visitor.user_permissions.add(Permission.objects.get(codename="change_purchaserequest"))
        approvals.submit(self.team, visitor)
        own = self.detail(approvals.current(self.team))
        self.assertEqual(reader.post(own, {"decision": "approved"}).status_code, 403)
        self.assertFalse(approvals.approved(self.team))

    def test_approval_does_not_transfer_to_live_or_override_deactivation(self):
        item = self.submit()
        self.staff.post(self.detail(item), {"decision": "approved"})
        self.assertTrue(approvals.approved(self.team))
        with self.settings(RAZORPAY_KEY_ID="rzp_live_example"):
            self.assertFalse(approvals.approved(self.team))
            self.assertContains(self.client.get("/purchase/"), "Request admin approval")
        self.team.active = False
        self.team.save()
        with self.assertRaises(ValueError):
            payments.start_order(self.team, self.plan, first_purchase=True)
        self.assertFalse(Payment.objects.exists())

    def test_old_checkout_cannot_unlock_unapproved_workspace(self):
        payment = Payment.objects.create(
            client=self.team,
            plan=self.plan,
            amount=self.plan.price,
            test_mode=True,
            razorpay_order_id="order_123",
        )
        self.assertRedirects(self.client.get(f"/pay/{payment.pk}/"), "/purchase/")
        with patch.object(razorpay, "attempts") as gateway:
            self.assertRedirects(
                self.client.post(f"/pay/{payment.pk}/", {"action": "check"}), "/purchase/"
            )
            gateway.assert_not_called()
        payments.record_event(payment, attempt())
        self.assertEqual(payment.status, "held")
        payments.update_refund(payment, attempt(amount_refunded=100))
        self.assertEqual(payment.status, "held")
        self.team.refresh_from_db()
        self.assertFalse(self.team.available)
