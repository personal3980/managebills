from datetime import time, timedelta

from dateutil.relativedelta import relativedelta
from django.db import transaction
from django.utils import timezone

from ledger.models import Client, DemoBudget, Document, RetiredIndex, SecurityCounter

from . import demo_budget, samples, vectors
from .imports import Record, store_records

PARTIES = [
    "Lumen Studio",
    "Orbit Systems",
    "Bluebird Labs",
    "Aster Supply",
    "Willow & Co.",
    "Peak Design",
    "Sage Interiors",
    "Arc Logistics",
    "Nimbus Cloud",
    "Atlas Foods",
    "Northstar Media",
    "Pine Retail",
]


def example_records(client):
    today = timezone.localdate()
    records = []
    for month in range(6):
        for i in range(10):
            index = month * 10 + i
            day = (today - relativedelta(months=month)).replace(day=1) + timedelta(days=i * 2)
            day = min(day, today)
            outgoing = i in (1, 3, 6, 8)
            paid = month >= 2 or (i in (0, 4, 6) and day < today)
            amount = (1250, 1850, 2800, 3200, 2050, 4000)[5 - month] * (1 + (i + month * 3) % 5)
            if outgoing:
                amount = [3500, 1820, 2150, 2400, 1900, 1350][month] * (1 + i % 4)
            disputed = i == 2 and not paid
            records.append(
                Record(
                    party=PARTIES[(index + 2 * month) % len(PARTIES)],
                    number=f"{'BILL' if outgoing else 'INV'}-{1080 - index}",
                    kind="payable" if outgoing else "receivable",
                    currency=client.currency,
                    issued=day,
                    issued_time=time(9 + i % 5, (7 * index + 12) % 60),
                    due=day + timedelta(days=12 if i % 2 else 30),
                    total=amount,
                    paid=amount if paid else 0,
                    paid_on=day if paid else None,
                    paid_time=time(15 + i % 3, (11 * index + 5) % 60) if paid else None,
                    disputed=amount // 2 if disputed else 0,
                    disputed_on=day if disputed else None,
                    reason="Quantity mismatch" if disputed else "",
                    category=("purchases" if i == 1 else "expense") if outgoing else "sales",
                    recurring="monthly" if i in (1, 8) and month == 0 else "none",
                    description="Studio services" if not outgoing else "Office supplies",
                )
            )
    return records


@transaction.atomic
def seed(client):
    if client.owner_id or not client.demo_until or not client.available:
        raise ValueError("Example bills require an active guest demo.")
    document, created = Document.objects.get_or_create(
        client=client, digest="demo", defaults={"name": "Example bills", "strategy": "seed"}
    )
    if created:
        store_records(document, example_records(client))


@transaction.atomic
def create_demo(budget_id=None, network_hash=""):
    now = timezone.now()
    deadline = now + timedelta(seconds=demo_budget.WINDOW)
    budget = None
    if budget_id:
        budget, _ = DemoBudget.objects.get_or_create(
            pk=budget_id, defaults={"expires_at": deadline, "network_hash": network_hash}
        )
    if budget is None or budget.expires_at <= now:
        budget = DemoBudget.objects.create(expires_at=deadline, network_hash=network_hash)
    client = Client.objects.create(
        name="Acme Studio", demo_until=budget.expires_at, demo_budget=budget
    )
    seed(client)
    return client


def sample(client, kind):
    """Keep the same templates for guest and signed-in customers."""
    if kind in ("csv", "xlsx"):
        return samples.register(client, excel=kind == "xlsx")
    if kind == "txt":
        return samples.expense_slip(client)
    if kind in ("pdf", "voucher"):
        return samples.form_pdf(client, voucher=kind == "voucher")
    raise ValueError("Unsupported sample format")


def purge_expired():
    from django.contrib.sessions.models import Session

    with vectors.lock:
        now = timezone.now()
        Client.objects.filter(demo_until__lte=now).delete()
        DemoBudget.objects.filter(expires_at__lte=now).delete()
        SecurityCounter.objects.filter(end__lte=now).delete()
        Session.objects.filter(expire_date__lte=now).delete()
        for retired in RetiredIndex.objects.all():
            vectors.drop(retired)
            retired.delete()
