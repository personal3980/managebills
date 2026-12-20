from django.core.management.base import BaseCommand
from django.db import transaction

from ledger.models import Plan


class Command(BaseCommand):
    help = "Add three example one-time plans. Existing plans and prices are left unchanged."

    @transaction.atomic
    def handle(self, **options):
        for name, price in [("Starter", 499), ("Professional", 999), ("Business", 1999)]:
            plan, created = Plan.objects.get_or_create(
                name=f"{name} (Test)",
                defaults={"price": price, "currency": "INR", "test_only": True},
            )
            self.stdout.write(
                f"{'Created' if created else 'Kept'} {plan.name} · {plan.currency} {plan.price:.2f}"
            )
