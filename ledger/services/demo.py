import csv
from datetime import timedelta
from io import StringIO

from dateutil.relativedelta import relativedelta
from django.db import transaction
from django.utils import timezone

from ledger.models import Client, Document, RetiredIndex

from . import vectors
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


def seed(client):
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
                    due=day + timedelta(days=12 if i % 2 else 30),
                    total=amount,
                    paid=amount if paid else 0,
                    paid_on=day if paid else None,
                    disputed=amount // 2 if disputed else 0,
                    disputed_on=day if disputed else None,
                    reason="Quantity mismatch" if disputed else "",
                    category=("purchases" if i == 1 else "expense") if outgoing else "sales",
                    recurring="monthly" if i in (1, 8) and month == 0 else "none",
                    description="Studio services" if not outgoing else "Office supplies",
                )
            )
    document = Document.objects.create(
        client=client, name="Example bills", digest="demo", strategy="seed"
    )
    store_records(document, records)


@transaction.atomic
def create_demo():
    client = Client.objects.create(
        name="Acme Studio", demo_until=timezone.now() + timedelta(minutes=30)
    )
    seed(client)
    return client


def sample(client, kind):
    today = timezone.localdate()
    row = dict(
        number="VCH-402",
        party="Cedar Print",
        kind="payable",
        issued=today,
        due=today + timedelta(days=10),
        total="1460.00",
        currency=client.currency,
        category="expense",
    )
    if kind == "csv":
        out = StringIO()
        writer = csv.DictWriter(out, fieldnames=row)
        writer.writeheader()
        for i in range(3):
            writer.writerow(
                {
                    **row,
                    "number": f"NEW-{i + 1}",
                    "party": PARTIES[i],
                    "total": (i + 1) * 1100,
                    "category": "sales",
                    "kind": "receivable",
                }
            )
        return out.getvalue()
    if kind == "pdf":
        row.update(
            number="INV-8801",
            party="Bright Works",
            kind="receivable",
            category="sales",
            total="2580",
        )
    return [f"{k}: {value}" for k, value in row.items()]


def purge_expired():
    from django.contrib.sessions.models import Session

    with vectors.lock:
        Client.objects.filter(demo_until__lte=timezone.now()).delete()
        Session.objects.filter(expire_date__lte=timezone.now()).delete()
        for retired in RetiredIndex.objects.all():
            vectors.drop(retired)
            retired.delete()
