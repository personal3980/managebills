"""Accrual reports. Positive balances are debits, negative balances credits."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from io import BytesIO
from textwrap import wrap

from dateutil.relativedelta import relativedelta
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from ledger.models import JournalEntry

from .books import balance_rows

TITLES = {"trading": "Trading account", "profit": "Profit and loss", "balance": "Balance sheet"}


def statements(client, year):
    start = date(year, client.fiscal_month, 1)
    end = start + relativedelta(years=1, days=-1)
    activity, balances = defaultdict(Decimal), defaultdict(Decimal)
    for row in balance_rows(client, end).filter(issued__lte=end):
        sale = row.kind == "receivable"
        signed = -row.total if sale else row.total
        balances[row.category] += signed
        balances["cash"] += row.paid if sale else -row.paid
        balances["receivables" if sale else "payables"] += row.balance if sale else -row.balance
        if row.issued >= start:
            activity[row.category] += signed
    for entry in JournalEntry.objects.filter(client=client, date__lte=end):
        for book in [balances, activity] if entry.date >= start else [balances]:
            book[entry.debit] += entry.amount
            book[entry.credit] -= entry.amount
    gross = -activity["sales"] - activity["purchases"]
    profit = gross - activity["income"] - activity["expense"]
    assets = sum(balances[a] for a in ("cash", "receivables", "inventory", "asset"))
    retained = -sum(balances[a] for a in ("sales", "purchases", "expense", "income"))
    financing = retained - balances["payables"] - balances["loans"] - balances["capital"]
    return (
        start,
        end,
        {
            "trading": [
                ("Sales", -activity["sales"]),
                ("Cost of sales, adjusted purchases", activity["purchases"]),
                ("Gross profit / (loss)", gross),
            ],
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
                ("Total assets", assets),
                ("Accounts payable", -balances["payables"]),
                ("Loans", -balances["loans"]),
                ("Capital", -balances["capital"]),
                ("Cumulative earnings", retained),
                ("Total liabilities and equity", financing),
            ],
        },
    )


def pdf(title, client, rows, footnote=""):
    buf = BytesIO()
    canvas = Canvas(buf, pagesize=A4)
    canvas.setTitle(title)

    def header():
        canvas.setFillColorRGB(0.25, 0.24, 0.78)
        canvas.setFont("Helvetica-Bold", 13)
        canvas.drawString(46, 788, "ManageBills")
        canvas.setFillColorRGB(0.09, 0.12, 0.21)
        canvas.setFont("Helvetica-Bold", 21)
        canvas.drawString(46, 735, title[:47])
        canvas.setFont("Helvetica", 11)
        canvas.drawString(46, 709, client.name[:65])
        canvas.drawRightString(545, 709, client.currency)
        return 659

    y = header()
    for label, value in rows:
        if y < 135:
            canvas.showPage()
            y = header()
        canvas.setStrokeColorRGB(0.9, 0.91, 0.95)
        canvas.line(46, y - 10, 545, y - 10)
        canvas.setFont("Helvetica", 11)
        canvas.drawString(46, y, label)
        canvas.setFont("Helvetica-Bold", 11)
        if isinstance(value, Decimal):
            value = f"{value:,.2f}"
        for part in wrap(str(value), 39) or [""]:
            canvas.drawRightString(545, y, part)
            y -= 15
            if y < 110:
                canvas.showPage()
                y = header()
        y -= 21
    canvas.setFont("Helvetica", 9)
    for i, line in enumerate(wrap(footnote, 107)):
        canvas.drawString(46, 82 - i * 13, line)
    canvas.save()
    return buf.getvalue()


def statement_pdf(client, kind, year):
    start, end, reports = statements(client, year)
    label = f"As at {end}" if kind == "balance" else f"{start} to {end}"
    return pdf(
        TITLES[kind],
        client,
        [("Financial year", label), *reports[kind]],
        "Management report based on imported bills, dated settlements and recorded journal entries. "
        "Purchases are expensed unless adjusted for stock. Verify opening balances, taxes, inventory and other "
        "adjustments before relying on these figures.",
    )


def bill_pdf(client, bill, as_of):
    return pdf(
        f"Bill {bill.number}",
        client,
        [
            ("Balance as of", as_of),
            ("Reference", bill.number),
            ("Party", bill.party.name),
            ("Type", bill.kind.title()),
            ("Issued", bill.issued),
            ("Due", bill.due),
            ("Description", bill.description),
            ("Amount", bill.total),
            ("Paid", bill.paid),
            ("Open dispute", bill.disputed),
            ("Remaining balance", bill.balance),
            ("Recurrence", bill.recurring),
        ],
        "Generated from this workspace's ledger. Disputed amounts are included in the remaining balance.",
    )
