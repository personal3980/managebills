from django.core.management.base import BaseCommand, CommandError

from ledger.models import Bill, Client, Passage
from ledger.services import vectors


class Command(BaseCommand):
    help = "Retry pending indexing, optionally rebuild a client's full collection."

    def add_arguments(self, parser):
        parser.add_argument("--client", type=int)
        parser.add_argument("--full", action="store_true")

    def handle(self, **options):
        clients = Client.objects.filter(active=True)
        if options["client"] is not None:
            clients = clients.filter(pk=options["client"])
            if not any(client.available for client in clients):
                raise CommandError("No active client matches that ID.")
        failures = []
        for client in clients:
            if not client.available:
                continue
            if options["full"]:
                Bill.objects.filter(party__client=client).update(indexed="")
                Passage.objects.filter(document__client=client).update(indexed="")
            if not vectors.sync(client):
                failures.append(client.pk)
        if failures:
            raise CommandError(f"Indexing pending for client IDs {failures}")
        self.stdout.write("Indexing complete.")
