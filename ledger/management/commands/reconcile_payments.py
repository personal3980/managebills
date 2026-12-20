import stripe
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from ledger.models import Payment
from ledger.payments import reconcile


class Command(BaseCommand):
    help = "Recheck unsettled checkouts against Stripe and replay verified outcomes."

    def handle(self, **options):
        if not settings.STRIPE_SECRET_KEY:
            raise CommandError("Stripe is not configured.")
        failures = []
        for payment in (
            Payment.objects.filter(status__in=["pending", "failed"])
            .exclude(stripe_id="")
            .iterator()
        ):
            try:
                reconcile(payment)
            except (stripe.StripeError, KeyError, ValueError):
                failures.append(payment.pk)
        if failures:
            raise CommandError(f"Could not reconcile payments {failures}")
        self.stdout.write("Reconciliation complete.")
