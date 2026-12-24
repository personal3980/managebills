"""Shared ledger semantics for the dashboard, assistant, reports and PDFs."""

from datetime import timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from django.db.models import Count, DecimalField, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone

from ledger.models import Bill, Dispute, Settlement

MONEY = DecimalField(max_digits=20, decimal_places=2)
ZERO = Decimal("0.00")
SECTIONS = ("overview", "receivable", "payable", "due", "disputes", "recurring", "future")


def event_amount(events):
    # Aggregate each relationship separately to avoid multiplying payments by disputes.
    sums = events.values("bill").annotate(value=Sum("amount")).values("value")
    return Coalesce(Subquery(sums), Value(ZERO), output_field=MONEY)


def settlement_amount(day, since=None):
    paid = Settlement.objects.filter(bill=OuterRef("pk"), date__lte=day).filter(
        Q(reversed_on__isnull=True) | Q(reversed_on__gt=day)
    )
    if since:
        paid = paid.filter(date__gte=since)
    return event_amount(paid)


def balance_rows(client, day=None, *, future=False):
    day = day or timezone.localdate()
    disputed = Dispute.objects.filter(bill=OuterRef("pk"), opened__lte=day).filter(
        Q(resolved__isnull=True) | Q(resolved__gt=day)
    )
    return (
        Bill.objects.filter(party__client=client, document__client=client)
        .filter(Q(issued__gt=day) if future else Q(issued__lte=day))
        .filter(Q(voided_on__isnull=True) | Q(voided_on__gt=day))
        .select_related("party", "document")
        .annotate(
            paid=settlement_amount(day),
            disputed=event_amount(disputed),
            balance=F("total") - F("paid"),
        )
    )


def select_section(rows, section, today):
    if section in ("receivable", "payable"):
        return rows.filter(kind=section)
    if section == "due":
        return rows.filter(due__lte=today, balance__gt=0)
    if section == "disputes":
        return rows.filter(disputed__gt=0)
    if section == "recurring":
        return rows.filter(kind="payable").exclude(recurring="none")
    return rows


def next_due(bill, today):
    if bill.recurring == "none":
        return bill.due
    step = {"weekly": 0, "monthly": 1, "quarterly": 3, "yearly": 12}[bill.recurring]
    diff = (today.year - bill.due.year) * 12 + today.month - bill.due.month
    n = max(int(bill.balance == 0), diff // step if step else (today - bill.due).days // 7)

    def nth(i):
        return bill.due + (relativedelta(months=step * i) if step else timedelta(weeks=i))

    return nth(n + 1) if nth(n) < today else nth(n)


def occurrences(bill, start, end=None):
    day = next_due(bill, start)
    while end is None or day <= end:
        yield day, bill.balance if day == bill.due else bill.total
        if not end or day >= end:
            break
        day = next_due(bill, day + timedelta(days=1))


def bill_status(b, today):
    if b.issued > today:
        return "Future"
    return (
        "Disputed"
        if b.disputed
        else "Paid"
        if b.balance == 0
        else "Overdue"
        if b.due < today
        else "Due today"
        if b.due == today
        else "Partial"
        if b.paid
        else "Pending"
    )


def serialize(b, today):
    return dict(
        id=b.id,
        number=b.number,
        party=b.party.name,
        kind=b.kind,
        status=bill_status(b, today),
        as_of=str(today),
        category=b.category,
        description=b.description,
        paid=str(b.paid),
        issued=str(b.issued),
        issued_time=b.issued_time.isoformat() if b.issued_time else "",
        due=str(b.due),
        total=str(b.total),
        balance=str(b.balance),
        disputed=str(b.disputed),
        recurring=b.recurring,
        next=str(next_due(b, today)),
        projected=str(next(occurrences(b, today))[1]),
        source_type=b.source_type,
        reference=b.reference,
    )


def chart(rows, today, months, section):
    forward = section in {"recurring", "future"}
    start = today.replace(day=1) - relativedelta(months=0 if forward else months - 1)
    end = start + relativedelta(months=months, days=-1) if forward else today
    points = {
        str(start + relativedelta(months=i))[:7]: dict(receivable=ZERO, payable=ZERO)
        for i in range(months)
    }
    if section == "recurring":
        label = "Scheduled payments by due month"
        for b in rows.iterator():
            for day, value in occurrences(b, today, end):
                points[str(day)[:7]][b.kind] += value
    else:
        basis, field, label = {
            "disputes": ("issued", "disputed", "Open disputed amounts by issue month"),
            "due": ("due", "balance", "Unpaid balances by due month"),
            "future": ("issued", "total", "Future bills by issue month"),
        }.get(section, ("issued", "total", "Billed amounts by issue month"))
        for row in (
            rows.filter(**{basis + "__range": (start, end)})
            .values("kind", month=TruncMonth(basis))
            .annotate(amount=Sum(field))
        ):
            points[str(row["month"])[:7]][row["kind"]] = row["amount"]
    return label, {
        k: {kind: f"{v:.2f}" for kind, v in group.items()} for k, group in points.items()
    }


def dashboard(client, section, search, sort, desc, page, months, status):
    today = timezone.localdate()
    all_rows = balance_rows(client)
    current = all_rows.filter(issued__lte=today, balance__gt=0)
    metrics = []
    for subset, field in [
        (current.filter(kind="receivable"), "balance"),
        (current.filter(kind="payable"), "balance"),
        (current.filter(due__lt=today), "balance"),
        (current.filter(disputed__gt=0), "disputed"),
    ]:
        metrics.append(subset.aggregate(value=Sum(field, default=ZERO), count=Count("id")))
    for metric in metrics:
        metric["value"] = f"{metric['value']:.2f}"
    rows = (
        balance_rows(client, future=True)
        if section == "future"
        else select_section(all_rows, section, today)
    )
    if search:
        rows = rows.filter(
            Q(party__name__icontains=search)
            | Q(number__icontains=search)
            | Q(description__icontains=search)
        )
    if status == "overdue":
        rows = rows.filter(balance__gt=0, due__lt=today)
    elif status == "open":
        rows = rows.filter(balance__gt=0)
    elif status == "paid":
        rows = rows.filter(balance=0)
    label, series = chart(rows, today, months, section)
    column = {
        "party": "party__name",
        "number": "number",
        "kind": "kind",
        "issued": "issued",
        "due": "due",
        "total": "total",
        "balance": "balance",
        "disputed": "disputed",
    }.get(sort, "issued")
    count = rows.count()
    pages = max(1, (count + 7) // 8)
    page = min(page, pages)
    if sort == "projected" and section == "recurring":
        rows = sorted(rows, key=lambda b: next(occurrences(b, today))[1], reverse=desc)
    elif sort == "next" and section == "recurring":
        rows = sorted(rows, key=lambda b: next_due(b, today), reverse=desc)
    else:
        rows = rows.order_by(("-" if desc else "") + column, "-pk")
    return dict(
        metrics=metrics,
        chart=series,
        measure=label,
        total=count,
        page=page,
        pages=pages,
        rows=[serialize(b, today) for b in rows[(page - 1) * 8 : page * 8]],
    )
