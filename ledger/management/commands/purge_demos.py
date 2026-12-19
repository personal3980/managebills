from django.core.management.base import BaseCommand

from ledger.services.demo import purge_expired


class Command(BaseCommand):
    help = "Remove expired demo workspaces and vector collections."

    def handle(self, **options):
        purge_expired()
