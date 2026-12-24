"""Build the same double entries for the final accounts, transaction register and CSV."""

import csv
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal
from io import StringIO

from django.db.models import Q

from ledger.models import Bill, JournalEntry, Settlement

ACCOUNTS = dict(JournalEntry.ACCOUNTS)
ACCOUNTS.update(
    cash="Cash and bank",
    asset="Other assets",
    expense="Expenses",
    income="Other income",
    earnings="Retained earnings",
)
EARNINGS = {"sales", "purchases", "expense", "income"}
TRADING = {"sales", "purchases", "inventory"}


@dataclass(frozen=True)
class Entry:
    day: date
    clock: time | None
    source: str
    reference: str
    particulars: str
    debit: str
    credit: str
    amount: Decimal

    @property
    def stamp(self):
        return self.clock.strftime("%H:%M:%S") if self.clock is not None else ""

    @property
    def sides(self):
        return ACCOUNTS.get(self.debit, ""), ACCOUNTS.get(self.credit, "")


def with_reversal(entry, day, clock, start, end):
    if not start or entry.day >= start:
        yield entry
    if day and day <= end and (not start or day >= start):
        yield Entry(
            day,
            clock,
            "Reversal",
            entry.reference,
            entry.particulars,
            entry.credit,
            entry.debit,
            entry.amount,
        )


def particulars(bill):
    if bill.document.strategy != "assistant":
        return bill.party.name
    if bill.party.name in ("Unspecified payee", "Unspecified payer"):
        return bill.description
    return f"{bill.party.name} · {bill.description}"


def postings(client, end, start=None):
    """Each bill, settlement and journal entry is independent, including many payments per bill."""
    bills = Bill.objects.filter(party__client=client, document__client=client, issued__lte=end)
    payments = Settlement.objects.filter(
        bill__party__client=client,
        bill__document__client=client,
        bill__issued__lte=end,
        date__lte=end,
    )
    adjustments = JournalEntry.objects.filter(client=client, date__lte=end)
    if start:
        bills = bills.filter(Q(issued__gte=start) | Q(voided_on__range=(start, end)))
        payments = payments.filter(Q(date__gte=start) | Q(reversed_on__range=(start, end)))
        adjustments = adjustments.filter(date__gte=start)
    bills = bills.select_related("party", "document").only(
        "document__strategy",
        "description",
        "issued",
        "issued_time",
        "voided_on",
        "voided_time",
        "kind",
        "source_type",
        "number",
        "party__name",
        "category",
        "total",
    )
    for b in bills.order_by("pk").iterator(chunk_size=500):
        sale = b.kind == "receivable"
        source = "Invoice" if sale else "Bill"
        if b.source_type.endswith("_voucher"):
            source = b.source_type.replace("_", " ").capitalize()
        entry = Entry(
            b.issued,
            b.issued_time,
            source,
            b.number,
            particulars(b),
            "receivables" if sale else b.category,
            b.category if sale else "payables",
            b.total,
        )
        yield from with_reversal(entry, b.voided_on, b.voided_time, start, end)
    payments = payments.select_related("bill__party", "bill__document").only(
        "bill__document__strategy",
        "bill__description",
        "date",
        "time",
        "reversed_on",
        "reversed_time",
        "amount",
        "bill__kind",
        "bill__number",
        "bill__party__name",
    )
    for p in payments.order_by("pk").iterator(chunk_size=500):
        b = p.bill
        sale = b.kind == "receivable"
        entry = Entry(
            p.date,
            p.time,
            "Receipt" if sale else "Payment",
            b.number,
            particulars(b),
            "cash" if sale else "payables",
            "receivables" if sale else "cash",
            p.amount,
        )
        yield from with_reversal(entry, p.reversed_on, p.reversed_time, start, end)
    for j in adjustments.order_by("pk").iterator(chunk_size=500):
        yield Entry(j.date, j.time, "Journal", f"JE-{j.pk}", j.memo, j.debit, j.credit, j.amount)


def opening_entries(start, balances):
    """Carry previous years forward once, closing past income and costs into equity."""
    balances = dict(balances)
    balances["earnings"] = sum(balances.pop(name, 0) for name in EARNINGS)
    for account, amount in sorted(balances.items()):
        if amount:
            yield Entry(
                start,
                None,
                "Opening",
                "B/F",
                "Balance brought forward",
                account if amount > 0 else "",
                account if amount < 0 else "",
                abs(amount),
            )


def details(kind, entries, start, opening):
    if kind == "balance":
        yield from opening_entries(start, opening)
    relevant = {"trading": TRADING, "profit": EARNINGS}.get(kind)
    for entry in sorted(entries, key=lambda e: (e.day, e.clock is None, e.clock or time.min)):
        if relevant is None or entry.debit in relevant or entry.credit in relevant:
            yield entry


def safe_text(value):
    # Keep untrusted bill references and memos literal when opened in a spreadsheet.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def as_csv(entries, currency):
    out = StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(
        [
            "Date",
            "Time",
            "Type",
            "Reference",
            "Party or memo",
            "Debit account",
            "Debit",
            "Credit account",
            "Credit",
            "Currency",
        ]
    )
    for e in entries:
        debit, credit = e.sides
        value = f"{e.amount:.2f}"
        writer.writerow(
            [
                e.day.isoformat(),
                e.stamp,
                e.source,
                safe_text(e.reference),
                safe_text(e.particulars),
                debit,
                value if debit else "",
                credit,
                value if credit else "",
                currency,
            ]
        )
    return out.getvalue().encode("utf-8-sig")
