from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection

from ledger.models import Plan


class Command(BaseCommand):
    help = "Migrate the Docker database and seed test plans only on a blank installation."

    def add_arguments(self, parser):
        parser.add_argument("--status", action="store_true", help="Check setup without writing.")

    def handle(self, **options):
        if options["status"]:
            self.stdout.write(f"ManageBills is ready at {settings.SITE_URL}/")
            count = Plan.objects.filter(test_only=True).count()
            self.stdout.write(f"Test plans in MySQL: {count}. Sample bills are demo-only.")
            if not get_user_model().objects.filter(is_superuser=True, is_active=True).exists():
                self.stdout.write(
                    "Create an admin with docker compose exec web python manage.py createsuperuser"
                )
            return

        blank = not connection.introspection.table_names()
        call_command("migrate", interactive=False)
        # Keep imported catalogs and intentional plan deletions intact.
        if blank and not Plan.objects.exists():
            call_command("seed_test_plans")
