from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from ledger import payment_review, payments, razorpay


class Command(BaseCommand):
    help = "Recheck unconfirmed orders against Razorpay."

    def handle(self, **options):
        if not razorpay.configured():
            raise CommandError("Razorpay is not configured.")
        failures = []
        orders = (
            payments.current_orders()
            .filter(
                status__in=[
                    "pending",
                    "authorized",
                    "failed",
                    "superseded",
                    "paid",
                    "disputed",
                    "refunded",
                    "rejected",
                    "held",
                ],
                updated__gte=timezone.now() - timedelta(days=90),
            )
            .order_by("updated")
        )
        for payment in orders.iterator():
            try:
                payment_review.sync(payment)
            except (razorpay.GatewayError, ValueError):
                failures.append(payment.pk)
        if failures:
            raise CommandError(f"Could not reconcile payments {failures}")
        self.stdout.write("Reconciliation complete.")
