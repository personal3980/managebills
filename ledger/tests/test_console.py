from decimal import Decimal
from unittest.mock import patch

from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission, User
from django.test import Client as Browser
from django.test import override_settings
from django.utils import timezone
from django_otp.plugins.otp_totp.models import TOTPDevice

from ledger import payments, razorpay
from ledger.models import Client, Payment, PaymentReview, Plan

from .base import LedgerCase
from .test_payments import attempt


@override_settings(RAZORPAY_KEY_ID="rzp_test_demo", RAZORPAY_KEY_SECRET="key-secret")
class ConsoleTests(LedgerCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = User.objects.create_superuser("ops", password="private-example")
        cls.device = TOTPDevice.objects.create(user=cls.admin, name="phone")
        cls.plan = Plan.objects.create(name="Starter", price=Decimal("30.50"))
        cls.order = Payment.objects.create(
            client=cls.team,
            amount=cls.plan.price,
            plan=cls.plan,
            test_mode=True,
            razorpay_order_id="order_123",
        )
        cls.path = f"/admin/ledger/payment/{cls.order.pk}/change/"

    def setUp(self):
        self.staff_login(self.admin, self.device)

    def staff_login(self, user, device):
        self.client.force_login(user)
        session = self.client.session
        session["otp_device_id"] = device.persistent_id
        session.save()

    def test_admin_routes(self):
        for path in (
            "",
            "reports/",
            "activity/",
            "find/?q=North",
            "ledger/payment/",
            "ledger/plan/",
            "ledger/plan/add/",
            "ledger/client/",
            "ledger/paymentevent/",
            "ledger/document/",
            "ledger/operation/",
            "ledger/journalentry/",
            "ledger/bill/",
            "auth/user/",
            "auth/group/",
            "otp_totp/totpdevice/",
            "password_change/",
            f"ledger/client/{self.team.pk}/change/",
            f"ledger/plan/{self.plan.pk}/change/",
        ):
            with self.subTest(path=path):
                response = self.client.get("/admin/" + path)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Admin workspace")
                self.assertNotContains(response, 'id="nav-sidebar"')
        self.assertContains(self.client.get(self.path), "Reject")
        self.assertContains(self.client.get("/admin/"), "North")

    def test_filters_export_totals_and_isolation(self):
        payments.record_event(self.order, attempt())
        payments.update_refund(self.order, attempt(amount_refunded=200))
        self.team.name = "=untrusted"
        self.team.save()
        demo = Client.objects.create(name="Demo team", demo_until=timezone.now())
        for team, mode, currency in (
            (demo, True, "INR"),
            (self.other, False, "INR"),
            (self.other, True, "USD"),
        ):
            Payment.objects.create(
                plan=self.plan,
                client=team,
                test_mode=mode,
                currency=currency,
                amount=100,
                status="paid",
            )
        report = self.client.get("/admin/reports/")
        self.assertEqual(report.context["totals"]["net"], Decimal("28.50"))
        self.assertEqual(sum(report.context["trend"]["gross"]), 3050)
        self.assertEqual(self.client.get("/admin/reports/?mode=live").context["totals"]["net"], 100)
        self.assertEqual(
            self.client.get("/admin/reports/?currency=USD").context["totals"]["net"], 100
        )
        self.assertEqual(
            self.client.get(
                "/admin/reports/?period=custom&start=2022-01-01&end=2020-12-01"
            ).status_code,
            400,
        )
        export = self.client.get(
            "/admin/ledger/payment/?export=csv&status=paid&q=Starter"
        ).content.decode()
        self.assertIn("'=untrusted", export)
        self.assertIn("30.50,30.50,2.00,28.50", export)
        self.assertNotIn("Demo team", export)
        self.assertNotIn("South", export)
        self.assertEqual(
            self.client.get("/admin/ledger/payment/?status=failed")
            .context["results"]
            .paginator.count,
            0,
        )

    def test_permissions_mfa_and_csrf(self):
        user = User.objects.create_user("viewer", is_staff=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.path).status_code, 302)
        self.staff_login(user, TOTPDevice.objects.create(user=user, name="phone"))
        self.assertEqual(self.client.get(self.path).status_code, 403)
        self.assertEqual(self.client.get("/admin/reports/?export=csv").status_code, 403)
        self.assertNotContains(self.client.get("/admin/"), "North")
        user.user_permissions.add(Permission.objects.get(codename="view_payment"))
        self.assertContains(self.client.get(self.path), "Read-only")
        self.assertEqual(self.client.post(self.path, {"action": "sync"}).status_code, 403)
        self.assertEqual(self.client.get("/admin/activity/").status_code, 403)
        self.client = Browser(enforce_csrf_checks=True)
        self.staff_login(self.admin, self.device)
        self.assertEqual(self.client.post(self.path, {"action": "sync"}).status_code, 403)

    def decision(self, action, amount="", **more):
        return {
            "ticket": self.client.get(self.path).context["ticket"],
            "reason": "Customer request",
            "action": action,
            "confirm": "on",
            "amount": amount,
        } | more

    @patch("ledger.razorpay.request")
    def test_approve_authorization_once(self, request):
        payments.record_event(self.order, attempt(status="authorized"))
        self.assertContains(self.client.get(self.path), "Approve")
        request.side_effect = [attempt(status="authorized"), attempt()]
        form = self.decision("approve")
        self.client.post(self.path, form)
        self.client.post(self.path, form)
        self.assertEqual(request.call_count, 2)
        request.assert_called_with(
            "POST", "payments/pay_123/capture", json={"amount": 3050, "currency": "INR"}
        )
        self.assertEqual(PaymentReview.objects.get().state, "completed")
        self.assertTrue(LogEntry.objects.filter(user=self.admin).exists())
        self.order.refresh_from_db()
        self.team.refresh_from_db()
        self.assertEqual(self.order.status, "paid")
        self.assertEqual(self.team.plan, self.plan)

    @patch("ledger.razorpay.attempts", return_value=[])
    def test_reject_blocks_late_entitlement(self, attempts):
        self.client.post(self.path, self.decision("reject"))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "rejected")
        payments.record_event(self.order, attempt())
        self.assertEqual(self.order.status, "held")
        payments.update_refund(self.order, attempt(amount_refunded=200))
        self.assertEqual(self.order.status, "held")
        self.team.refresh_from_db()
        self.assertIsNone(self.team.plan)

    def refund(self, amount, status="processed"):
        return {
            "id": "rfnd_example",
            "payment_id": "pay_123",
            "status": status,
            "amount": amount,
            "currency": "INR",
        }

    @patch("ledger.razorpay.request")
    def test_refund_and_duplicate_protection(self, request):
        payments.record_event(self.order, attempt())
        request.side_effect = [
            attempt(),
            self.refund(500),
            attempt(amount_refunded=500),
            attempt(amount_refunded=500),
            self.refund(2550),
            attempt(amount_refunded=3050, status="refunded"),
        ]
        form = self.decision("refund", "5.00")
        self.client.post(self.path, form)
        self.client.post(self.path, form)
        self.assertEqual(request.call_count, 3)
        self.order.refresh_from_db()
        self.assertEqual(self.order.refunded_cents, 500)
        self.client.post(self.path, self.decision("refund", "25.50"))
        self.order.refresh_from_db()
        self.team.refresh_from_db()
        self.assertTrue(self.team.requires_purchase)
        self.assertEqual(self.order.status, "refunded")

    @patch("ledger.razorpay.request")
    def test_timeout_retry_reuses_idempotency_key(self, request):
        payments.record_event(self.order, attempt())
        request.side_effect = [
            attempt(),
            razorpay.GatewayError,
            attempt(),
            self.refund(200),
            attempt(amount_refunded=200),
        ]
        self.client.post(self.path, self.decision("refund", "2"))
        self.assertEqual(PaymentReview.objects.get().state, "unconfirmed")
        self.assertNotContains(self.client.get(self.path), 'data-open="refund"')
        self.client.post(self.path, self.decision("retry", "2"))
        self.assertEqual(request.call_args_list[1], request.call_args_list[3])
        self.assertEqual(PaymentReview.objects.get().state, "completed")

    @patch("ledger.razorpay.request")
    def test_denies_invalid_refunds_and_mode_swaps(self, request):
        payments.record_event(self.order, attempt())
        for amount in ("-1", "0", "40", "0.001", "xx"):
            self.client.post(self.path, self.decision("refund", amount))
        self.client.post(self.path, self.decision("refund", "1", confirm=""))
        self.client.post(self.path, self.decision("refund", "1", ticket="wrong"))
        with self.settings(RAZORPAY_KEY_ID="rzp_live_fake"):
            self.assertEqual(
                self.client.post(self.path, self.decision("refund", "1")).status_code, 403
            )
        request.assert_not_called()
        request.return_value = attempt(order="order_other")
        self.client.post(self.path, self.decision("refund", "1"))
        self.assertEqual(request.call_count, 1)
        self.assertFalse(PaymentReview.objects.exists())

    @patch("ledger.razorpay.request")
    def test_pending_refund_needs_provider_confirmation(self, gateway):
        payments.record_event(self.order, attempt())
        gateway.side_effect = [attempt(), self.refund(100, "pending")]
        self.client.post(self.path, self.decision("refund", "1.00"))
        self.order.refresh_from_db()
        self.assertEqual(self.order.refunded_cents, 0)
        self.assertEqual(PaymentReview.objects.get().state, "pending")
        self.assertContains(self.client.get("/admin/"), "1 payment needs review")
        self.assertContains(self.client.get("/admin/ledger/payment/?status=review"), "North")
        self.assertNotContains(self.client.get(self.path), 'data-open="refund"')
        gateway.side_effect = [self.refund(100), attempt(amount_refunded=100)]
        with patch("ledger.razorpay.attempts", return_value=[attempt(amount_refunded=100)]):
            self.client.post(self.path, {"action": "sync"})
        self.order.refresh_from_db()
        self.assertEqual(self.order.refunded_cents, 100)
        self.assertEqual(PaymentReview.objects.get().state, "completed")
        self.assertNotContains(self.client.get("/admin/ledger/payment/?status=review"), "North")

    @patch("ledger.razorpay.request")
    def test_distinct_review_and_refund_permissions(self, gateway):
        user = User.objects.create_user("reviewer", is_staff=True)
        self.staff_login(user, TOTPDevice.objects.create(user=user, name="phone"))
        user.user_permissions.add(
            *Permission.objects.filter(codename__in=["view_payment", "review_payment"])
        )
        payments.record_event(self.order, attempt(status="authorized"))
        self.assertContains(self.client.get(self.path), 'data-open="approve"')
        self.assertNotContains(self.client.get(self.path), 'data-open="refund"')
        payments.record_event(self.order, attempt())
        self.assertEqual(
            self.client.post(self.path, self.decision("refund", "1.00")).status_code, 403
        )
        gateway.assert_not_called()

    def test_clients_and_plans_edit_without_overwriting_order(self):
        url = f"/admin/ledger/plan/{self.plan.pk}/change/"
        response = self.client.post(
            url,
            {
                "name": "Plus",
                "price": "100",
                "currency": "INR",
                "daily_ai_cents": "250",
                "monthly_ai_cents": "2500",
                "active": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.plan.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.plan.price, 100)
        self.assertEqual(self.order.amount, Decimal("30.50"))
        url = f"/admin/ledger/client/{self.team.pk}/change/"
        response = self.client.post(
            url,
            {
                "name": "North Updated",
                "owner": self.user.pk,
                "currency": "INR",
                "fiscal_month": "7",
                "plan": self.plan.pk,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.team.refresh_from_db()
        self.assertFalse(self.team.active)
        self.assertEqual(self.team.fiscal_month, 7)
        self.assertEqual(self.team.plan, self.plan)
