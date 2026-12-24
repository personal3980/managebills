"""A4 register pages for individual statements and the full debit/credit journal."""

from decimal import Decimal
from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen.canvas import Canvas

from .accounts import account, draw_summary, money
from .fonts import face_for, shape
from .invoices import BOLD, INK, LINE, MUTED, REGULAR, TEAL, wrap

WIDTH, HEIGHT = landscape(A4)
LEFT, RIGHT = 30, WIDTH - 30
ROW_TOP, ROW_BOTTOM = 139, 509
GUIDE = {
    "trading": "Sales, purchases and stock entries. The summary shows the gross result.",
    "profit": "Includes the entries behind gross profit, other income and expenses.",
    "balance": "Opening balances and movements. The summary shows the closing balances.",
    "journal": "All invoices, bills, payments, receipts and adjustments for the financial year.",
}


def paginate(entries):
    """Measure long references and memos before placing a whole entry on a page."""
    pages, rows, top = [], [], ROW_TOP
    for e in entries:
        # The 119 pt column fits a full voucher ID with a 9 pt gap before the memo.
        reference = wrap(" ".join(e.reference.split()), 110, 9.5, BOLD)
        party = wrap(" ".join(e.particulars.split()), 142, 9.5)
        height = max(2, len(reference) + 1, len(party)) * 12 + 12
        if top + height > ROW_BOTTOM and rows:
            pages.append(rows)
            rows, top = [], ROW_TOP
        rows.append((top, height, e, reference, party))
        top += height
    if rows:
        pages.append(rows)
    return pages


def render(client, kind, start, end, reports, entries):
    book = account(kind, reports) if reports is not None else None
    summary = book is not None
    title = book.title if book else "Debit and Credit Register"
    sheets = paginate(entries)
    if not summary and not sheets:
        sheets = [[]]
    count = len(sheets) + int(summary)
    buf = BytesIO()
    page = Canvas(buf, pagesize=(WIDTH, HEIGHT))
    page.setTitle(f"{title} - {client.name} - {end}")
    page.setAuthor("ManageBills")
    if summary:
        draw_summary(page, client, kind, start, end, book, count)
    debit = sum((e.amount for e in entries if e.debit), Decimal(0))
    credit = sum((e.amount for e in entries if e.credit), Decimal(0))
    if debit != credit:
        raise ValueError("Journal entries do not balance")

    def text(x, y, value, size=9.5, font=REGULAR, color=INK, right=False, limit=None):
        font = face_for(value, font)
        if limit:
            natural = pdfmetrics.stringWidth(value, font, size)
            if natural > limit:
                size *= limit / natural
        page.setFont(font, size)
        page.setFillColor(HexColor(color))
        draw = page.drawRightString if right else page.drawString
        draw(x, HEIGHT - y, value, shaping=shape(value))

    def rect(x, top, w, h, color):
        page.setFillColor(HexColor(color))
        page.rect(x, HEIGHT - top - h, w, h, stroke=0, fill=1)

    def amount(x, y, value, color, size=9.5):
        text(x, y, money(value, client.currency), size, BOLD, color, right=True, limit=93)

    for n, rows in enumerate(sheets, 1 + int(summary)):
        rect(LEFT, 25, 4, 43, TEAL)
        text(46, 36, client.name, 11, BOLD, TEAL, limit=500)
        heading = title + "  /  Entries" if summary else title
        text(46, 64, heading, 21, BOLD)
        text(RIGHT, 36, f"{start:%d %b %Y}  -  {end:%d %b %Y}", 11, BOLD, right=True)
        text(RIGHT, 62, f"Amounts in {client.currency}", 10, REGULAR, MUTED, right=True)
        text(LEFT, 92, GUIDE[kind], 10, REGULAR, MUTED)
        text(
            RIGHT,
            92,
            f"{len(entries):,} entries" if len(entries) != 1 else "1 entry",
            10,
            BOLD,
            TEAL,
            right=True,
        )
        rect(LEFT, ROW_TOP - 30, RIGHT - LEFT, 30, INK)
        for x, label in [
            (39, "DATE / TIME"),
            (125, "REFERENCE"),
            (244, "PARTY / MEMO"),
            (404, "DEBIT ACCOUNT"),
            (599, "DR. AMOUNT"),
            (616, "CREDIT ACCOUNT"),
            (802, "CR. AMOUNT"),
        ]:
            text(x, ROW_TOP - 12, label, 8.5, BOLD, "#ffffff", right=label.endswith("AMOUNT"))

        bottom = ROW_TOP
        for i, (top, h, e, reference, party) in enumerate(rows):
            bottom = top + h
            if i % 2:
                rect(LEFT, top, RIGHT - LEFT, h, "#f3f7fa")
            rect(LEFT, bottom - 0.5, RIGHT - LEFT, 0.5, LINE)
            y = top + 15
            text(39, y, e.day.strftime("%d %b %Y"), 9, BOLD)
            text(39, y + 12, e.stamp or "—", 9, REGULAR, MUTED)
            for j, part in enumerate(reference):
                text(125, y + j * 12, part, 9.5, BOLD)
            text(125, y + len(reference) * 12, e.source, 8.5, REGULAR, MUTED)
            for j, part in enumerate(party):
                text(244, y + j * 12, part)
            dr, cr = e.sides
            if dr:
                text(404, y, dr, limit=87)
                amount(599, y, e.amount, TEAL)
            if cr:
                text(616, y, cr, limit=87)
                amount(802, y, e.amount, INK)
        if not rows:
            text(39, ROW_TOP + 25, "No entries for this financial year.", 10, REGULAR, MUTED)
            bottom += 45
        if n == count:
            rect(LEFT, bottom, RIGHT - LEFT, 34, "#e3f4ef")
            text(39, bottom + 21, "Total posted", 10.5, BOLD)
            amount(599, bottom + 21, debit, TEAL, 10.5)
            amount(802, bottom + 21, credit, INK, 10.5)
        else:
            text(39, bottom + 19, "Continued on the next page", 9, REGULAR, MUTED)
        rect(LEFT, 555, RIGHT - LEFT, 0.7, LINE)
        text(
            LEFT,
            574,
            "Times use the 24-hour clock. A dash means no time was recorded.",
            9,
            REGULAR,
            MUTED,
        )
        text(RIGHT, 574, f"ManageBills   /   {n} of {count}", 9, BOLD, MUTED, right=True)
        page.showPage()
    page.save()
    return buf.getvalue()
