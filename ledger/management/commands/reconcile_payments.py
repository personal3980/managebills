from django.core.management.base import BaseCommand, CommandError

from ledger import payments, razorpay


class Command(BaseCommand):
    help = "Recheck unconfirmed orders against Razorpay."

    def handle(self, **options):
        if not razorpay.configured():
            raise CommandError("Razorpay is not configured.")
        failures = []
        orders = payments.current_orders().filter(
            status__in=["pending", "failed", "authorized", "superseded"]
        )
        for payment in orders.iterator():
            try:
                payments.reconcile(payment)
            except (razorpay.GatewayError, ValueError):
                failures.append(payment.pk)
        if failures:
            raise CommandError(f"Could not reconcile payments {failures}")
        self.stdout.write("Reconciliation complete.")
