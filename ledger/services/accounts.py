"""Two-sided final accounts. Amounts stay decimal through the last printed line."""

from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

FONTS = Path(__file__).resolve().parent.parent / "fonts"
for name, weight in [("Pen", "Regular"), ("PenBold", "Bold")]:
    pdfmetrics.registerFont(TTFont(name, str(FONTS / f"Kalam-{weight}.ttf")))

INK = "#1c4386"
DARK = "#162f60"
RED = "#b0494c"
RULE = "#a5c2dd"
ZERO = Decimal("0.00")


@dataclass
class Account:
    title: str
    debit: list
    credit: list
    transfer: str = ""

    @property
    def total(self):
        left = sum((amount for _, amount in self.debit if amount is not None), ZERO)
        right = sum((amount for _, amount in self.credit if amount is not None), ZERO)
        if left != right:
            raise ValueError(f"{self.title} does not balance")
        return left


def account(kind, reports):
    trading = dict(reports["trading"])
    profit = dict(reports["profit"])
    balance = dict(reports["balance"])
    gross = trading["Gross profit / (loss)"]
    net = profit["Net profit / (loss)"]
    dr, cr = [], []

    def post(label, debit_amount, *, zero_side="dr"):
        side = dr if debit_amount > 0 or (not debit_amount and zero_side == "dr") else cr
        side.append((("To " if side is dr else "By ") + label, abs(debit_amount)))

    if kind == "trading":
        post("Opening stock", trading["Opening stock"])
        post("Purchases", trading["Purchases"])
        if trading["Other stock movements"]:
            post("Other stock movements", trading["Other stock movements"])
        post("Sales", -trading["Sales"], zero_side="cr")
        post("Closing stock", -trading["Closing stock"], zero_side="cr")
        transfer = "To Gross profit c/d" if gross >= 0 else "By Gross loss c/d"
        (dr if gross >= 0 else cr).append((transfer, abs(gross)))
        return Account("Trading Account", dr, cr, transfer)

    if kind == "profit":
        if gross >= 0:
            cr.append(("By Gross profit b/d", gross))
        else:
            dr.append(("To Gross loss b/d", -gross))
        expenses = reports["expense_detail"]
        if len(expenses) > 1 and all(value >= 0 for _, value in expenses):
            dr.append(("To Operating expenses", None))
            dr.extend(("    " + name, amount) for name, amount in expenses)
        else:
            post("Operating expenses", profit["Operating expenses"])
        post("Other income", -profit["Other income"], zero_side="cr")
        transfer = (
            "To Net profit transferred to Capital A/c"
            if net >= 0
            else "By Net loss transferred to Capital A/c"
        )
        (dr if net >= 0 else cr).append((transfer, abs(net)))
        return Account("Profit and Loss Account", dr, cr, transfer)

    # A balance sheet is a statement of closing balances, so no To/By prefixes.
    # Losses reduce equity. An overdrawn bank account belongs with liabilities.
    cash = balance["Cash / (overdraft)"]
    dr.extend([("Other assets", balance["Other assets"]), ("Closing stock", balance["Inventory"])])
    cr.extend(
        [
            ("Capital", balance["Capital"]),
            ("Retained earnings b/f", balance["Cumulative earnings"] - net),
            ("Add net profit" if net >= 0 else "Less net loss", net),
            ("Loans", balance["Loans"]),
        ]
    )
    debtors, creditors = balance["Accounts receivable"], balance["Accounts payable"]
    if debtors < 0:
        cr.append(("Advances from customers", -debtors))
    else:
        dr.append(("Sundry debtors", debtors))
    if creditors < 0:
        dr.append(("Advances to suppliers", -creditors))
    else:
        cr.append(("Sundry creditors", creditors))
    if cash < 0:
        cr.append(("Bank overdraft", -cash))
    else:
        dr.append(("Cash and bank", cash))
    return Account("Balance Sheet", dr, cr)


def money(amount, currency):
    value = f"{abs(amount):,.2f}"
    if currency == "INR":
        integer, fraction = value.replace(",", "").split(".")
        groups = [integer[-3:]]
        integer = integer[:-3]
        while integer:
            groups.append(integer[-2:])
            integer = integer[:-2]
        value = ",".join(reversed(groups)) + "." + fraction
    return f"({value})" if amount < 0 else value


def render(client, kind, start, end, reports):
    book = account(kind, reports)
    buf = BytesIO()
    width, height = landscape(A4)
    page = Canvas(buf, pagesize=(width, height))
    page.setTitle(f"{book.title} - {client.name} - {end}")
    page.setAuthor("ManageBills")
    page.setFillColor(HexColor("#fffef9"))
    page.rect(0, 0, width, height, fill=1, stroke=0)
    mid = width / 2
    margin = 32
    half = mid - margin
    amount_width = 128
    top = height - 139
    line_height = 31
    slots = max(8, len(book.debit), len(book.credit))
    baseline = top - 30
    total_y = baseline - slots * line_height
    bottom = total_y - 34

    def line(x, y, x2, y2, color=RULE, weight=0.6):
        page.setStrokeColor(HexColor(color))
        page.setLineWidth(weight)
        page.line(x, y, x2, y2)

    def write(x, y, text, size=15, face="Pen", align="left", color=INK, limit=None):
        text = str(text)
        natural = pdfmetrics.stringWidth(text, face, size)
        if limit and natural > limit:
            size *= limit / natural
        page.setFillColor(HexColor(color))
        page.setFont(face, size)
        {"left": page.drawString, "center": page.drawCentredString, "right": page.drawRightString}[
            align
        ](x, y, text)

    year = str(start.year) if start.year == end.year else f"{start.year}-{str(end.year)[-2:]}"
    write(margin, height - 34, "FY  " + year, 12, "PenBold", color=RED)
    write(
        width - margin,
        height - 34,
        "Folio  " + {"trading": "01", "profit": "02", "balance": "03"}[kind],
        12,
        "PenBold",
        "right",
        RED,
    )
    write(mid, height - 35, client.name, 18, "PenBold", "center", DARK, limit=width - 270)
    write(mid, height - 68, book.title, 26, "PenBold", "center", DARK)
    span = pdfmetrics.stringWidth(book.title, "PenBold", 26) / 2
    line(mid - span, height - 72, mid + span, height - 72, DARK, 1.0)
    period = (
        f"As at {end:%d %B %Y}"
        if kind == "balance"
        else f"For the year from {start:%d %B %Y} to {end:%d %B %Y}"
    )
    write(mid, height - 97, period, 14, "Pen", "center")

    for i in range(slots + 1):
        y = baseline - i * line_height
        line(margin, y, width - margin, y)
    for y in [top, baseline, total_y, bottom, bottom - 3]:
        line(margin, y, width - margin, y, DARK, 1.0 if y != bottom - 3 else 0.7)
    for x in [margin, width - margin, mid - 1.3, mid + 1.3]:
        line(x, top, x, bottom, DARK, 0.85)
    for x in [mid - amount_width, width - margin - amount_width]:
        line(x, top, x, bottom, RED, 0.8)
    for side, entries in enumerate([book.debit, book.credit]):
        x = margin + side * half
        value_x = x + half - 11
        write(
            width - margin if side else margin,
            top + 7,
            "Cr." if side else "Dr.",
            17,
            "PenBold",
            "right" if side else "left",
            DARK,
        )
        column = (
            ("Liabilities & Capital" if side else "Assets") if kind == "balance" else "Particulars"
        )
        write(x + (half - amount_width) / 2, top - 21, column, 16, "PenBold", "center", DARK)
        write(
            x + half - amount_width / 2,
            top - 21,
            f"Amount ({client.currency})",
            14,
            "PenBold",
            "center",
            DARK,
        )
        for i, (label, value) in enumerate(entries):
            transfer = label == book.transfer
            y = baseline - 22 - (slots - 1 if transfer else i) * line_height
            face = "PenBold" if transfer else "Pen"
            if len(label) > 40:
                label = label[:37] + "..."
            write(x + 11, y, label, 15, face, limit=half - amount_width - 21)
            if value is not None:
                write(
                    value_x,
                    y,
                    money(value, client.currency),
                    15,
                    face,
                    "right",
                    limit=amount_width - 20,
                )
        write(x + 11, total_y - 23, "Total", 17, "PenBold", color=DARK)
        write(
            value_x,
            total_y - 23,
            money(book.total, client.currency),
            16,
            "PenBold",
            "right",
            DARK,
            amount_width - 20,
        )

    notes = {
        "trading": "Gross profit or loss is carried to the Profit and Loss Account.",
        "profit": "Net profit increases capital. Net loss reduces capital.",
        "balance": "Figures in parentheses are deductions from the corresponding balance.",
    }
    write(margin, bottom - 30, notes[kind], 12)
    write(
        margin,
        32,
        "Based on recorded bills, settlements and journal entries.",
        9,
        "Helvetica",
        color="#586d89",
    )
    write(width - margin, 32, "ManageBills   /   1 of 1", 9, "Helvetica", "right", "#586d89")
    page.save()
    return buf.getvalue()
