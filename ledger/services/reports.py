"""Accrual reports. Positive balances are debits, negative balances credits."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from dateutil.relativedelta import relativedelta

from . import invoices, journal, register

TITLES = {
    "trading": "Trading account",
    "profit": "Profit and loss account",
    "balance": "Balance sheet",
}
EXPORTS = {
    "journal": (
        "Debit and credit register",
        "book-open",
        "Every transaction with both accounts side by side",
    ),
    "trading": (TITLES["trading"], "file-chart-column", "Sales, purchases and stock movements"),
    "profit": (TITLES["profit"], "chart-no-axes-combined", "Gross result, income and expenses"),
    "balance": (TITLES["balance"], "scale", "Opening balances, movements and closing position"),
}


def period(client, year):
    start = date(year, client.fiscal_month, 1)
    end = start + relativedelta(years=1, days=-1)
    return start, end


def statements(client, year):
    return for_period(client, *period(client, year))


def for_period(client, start, end):
    activity, balances, opening = defaultdict(Decimal), defaultdict(Decimal), defaultdict(Decimal)
    entries = []
    expenses = defaultdict(Decimal)
    stock_adjustment = Decimal(0)
    for entry in journal.postings(client, end):
        balances[entry.debit] += entry.amount
        balances[entry.credit] -= entry.amount
        if entry.day < start:
            opening[entry.debit] += entry.amount
            opening[entry.credit] -= entry.amount
            continue
        entries.append(entry)
        if entry.debit == "expense" and (
            entry.source == "Bill" or entry.source.endswith(" voucher")
        ):
            expenses[entry.particulars] += entry.amount
        activity[entry.debit] += entry.amount
        activity[entry.credit] -= entry.amount
        if {entry.debit, entry.credit} == {"inventory", "purchases"}:
            stock_adjustment += entry.amount if entry.debit == "inventory" else -entry.amount
    gross = -activity["sales"] - activity["purchases"]
    profit = gross - activity["income"] - activity["expense"]
    assets = sum(balances[a] for a in ("cash", "receivables", "inventory", "asset"))
    retained = -sum(balances[a] for a in ("sales", "purchases", "expense", "income"))
    financing = retained - balances["payables"] - balances["loans"] - balances["capital"]
    # Present overdrafts and advances on the opposite side of the balance sheet.
    reclassified = sum(max(0, -balances[name]) for name in ("cash", "receivables"))
    reclassified += max(0, balances["payables"])
    # The summary covers the largest suppliers. The register retains every entry.
    detail = sorted(expenses.items(), key=lambda item: (-item[1], item[0]))[:4]
    remaining = activity["expense"] - sum(value for _, value in detail)
    if remaining:
        detail.append(("Other expenses and adjustments", remaining))
    return (
        start,
        end,
        {
            "trading": [
                ("Opening stock", balances["inventory"] - activity["inventory"]),
                ("Purchases", activity["purchases"] + stock_adjustment),
                ("Other stock movements", activity["inventory"] - stock_adjustment),
                ("Closing stock", balances["inventory"]),
                ("Sales", -activity["sales"]),
                ("Cost of sales, adjusted purchases", activity["purchases"]),
                ("Gross profit / (loss)", gross),
            ],
            "expense_detail": detail,
            "entries": entries,
            "opening": opening,
            "profit": [
                ("Gross profit / (loss)", gross),
                ("Other income", -activity["income"]),
                ("Operating expenses", activity["expense"]),
                ("Net profit / (loss)", profit),
            ],
            "balance": [
                ("Cash / (overdraft)", balances["cash"]),
                ("Accounts receivable", balances["receivables"]),
                ("Inventory", balances["inventory"]),
                ("Other assets", balances["asset"]),
                ("Total assets", assets + reclassified),
                ("Accounts payable", -balances["payables"]),
                ("Loans", -balances["loans"]),
                ("Capital", -balances["capital"]),
                ("Cumulative earnings", retained),
                ("Total liabilities and equity", financing + reclassified),
            ],
        },
    )


def export_data(client, kind, year):
    if kind == "journal":
        start, end = period(client, year)
        rows = journal.postings(client, end, start)
        reports = None
        opening = {}
    else:
        start, end, reports = statements(client, year)
        rows, opening = reports["entries"], reports["opening"]
    return start, end, reports, list(journal.details(kind, rows, start, opening))


def statement_pdf(client, kind, year):
    start, end, reports, entries = export_data(client, kind, year)
    return register.render(client, kind, start, end, reports, entries)


def statement_csv(client, kind, year):
    *_, entries = export_data(client, kind, year)
    return journal.as_csv(entries, client.currency)


def bill_pdf(client, bill, as_of):
    return invoices.render(client, bill, as_of)
