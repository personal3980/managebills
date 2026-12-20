"""Fictional business documents for both signed-in and guest workspaces."""

import csv
from datetime import timedelta
from decimal import Decimal
from io import BytesIO, StringIO

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from .fonts import face_for, shape

FILES = [
    ("pdf", "invoice.pdf", "Sales invoice", "Bright Works · 3 items"),
    ("voucher", "payment-voucher.pdf", "Payment voucher", "Marigold Press · Paid in full"),
    ("csv", "bills.csv", "Bills register", "3 bills · Partial payment and dispute"),
    ("xlsx", "bill-register.xlsx", "Excel register", "4 bills · Rent, purchases and sales"),
    ("txt", "voucher.txt", "Expense voucher", "Cedar Print · Awaiting payment"),
]
HEADINGS = {
    "Bill no.": "number",
    "Counterparty": "party",
    "Type": "kind",
    "Issue date": "issued",
    "Due date": "due",
    "Currency": "currency",
    "Bill amount": "total",
    "Paid amount": "paid",
    "Payment date": "paid_on",
    "Disputed amount": "disputed",
    "Dispute date": "disputed_on",
    "Reason": "reason",
    "Account": "category",
    "Frequency": "recurring",
    "Description": "description",
}
COLUMNS = {label.lower(): name for label, name in HEADINGS.items()}
COLUMNS.update({"issue time": "issued_time", "payment time": "paid_time"})
NOTICE = "SAMPLE DOCUMENT   /   FOR PRACTICE ONLY"
NAVY = "#14304a"
TEAL = "#00796d"
MUTED = "#566b7d"


def register(client, excel=False):
    today = timezone.localdate()

    def ago(days):
        return today - timedelta(days=days)

    if excel:
        rows = [
            [
                "PO-4712",
                "Banyan Paper Mills",
                "payable",
                ago(24),
                ago(-6),
                client.currency,
                18900,
                6300,
                ago(7),
                0,
                None,
                "",
                "purchases",
                "none",
                "Uncoated A3 paper, 60 reams",
            ],
            [
                "SI-2514",
                "Iris Retail",
                "receivable",
                ago(35),
                ago(5),
                client.currency,
                32450,
                10000,
                ago(16),
                2450,
                ago(4),
                "Damaged cartons",
                "sales",
                "none",
                "Retail packaging, autumn order",
            ],
            [
                "RE-0612",
                "Eastgate Offices",
                "payable",
                ago(2),
                ago(-5),
                client.currency,
                12500,
                0,
                None,
                0,
                None,
                "",
                "expense",
                "monthly",
                "Studio rent",
            ],
            [
                "FA-0318",
                "Orchard Machines",
                "payable",
                ago(13),
                ago(-2),
                client.currency,
                7850,
                7850,
                ago(3),
                0,
                None,
                "",
                "asset",
                "none",
                "Desktop label printer",
            ],
        ]
    else:
        rows = [
            [
                "SI-8401",
                "Maple & Finch",
                "receivable",
                ago(25),
                ago(10),
                client.currency,
                16800,
                4800,
                ago(14),
                0,
                None,
                "",
                "sales",
                "none",
                "Window signage and installation",
                "09:25:00",
                "14:08:20",
            ],
            [
                "PO-1638",
                "Terra Boards",
                "payable",
                ago(8),
                ago(-7),
                client.currency,
                4360,
                0,
                None,
                560,
                ago(2),
                "Short delivery",
                "purchases",
                "none",
                "Recycled display boards",
                "11:15:00",
                None,
            ],
            [
                "UT-2386",
                "Silverline Networks",
                "payable",
                ago(4),
                ago(-6),
                client.currency,
                1450,
                0,
                None,
                0,
                None,
                "",
                "expense",
                "monthly",
                "Business broadband",
                "16:40:00",
                None,
            ],
        ]
    if not excel:
        out = StringIO()
        writer = csv.writer(out)
        writer.writerow([*HEADINGS, "Issue time", "Payment time"])
        writer.writerows(rows)
        return out.getvalue()

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Bill register"
    sheet.append(list(HEADINGS))
    for row in rows:
        sheet.append(row)
    sheet.freeze_panes = "C2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.sheet_view.showGridLines = False
    sheet.row_dimensions[1].height = 29
    for col, size in enumerate([16, 25, 17, 17, 17, 14, 19, 18, 19, 21, 18, 24, 16, 14, 38], 1):
        sheet.column_dimensions[get_column_letter(col)].width = size
    for i, row in enumerate(sheet.rows, 1):
        for cell in row:
            color = "153450" if i == 1 else ("E8F4F2" if i % 2 == 0 else "F7FAFC")
            cell.fill = PatternFill("solid", fgColor=color)
            cell.font = Font(
                name="Calibri", size=11, bold=i == 1, color="FFFFFF" if i == 1 else "153450"
            )
            cell.alignment = Alignment(
                vertical="center",
                indent=1,
                horizontal="right" if cell.column in (7, 8, 10) else "left",
            )
            if i > 1 and cell.column in (7, 8, 10):
                cell.number_format = "#,##0.00"
            if cell.is_date:
                cell.number_format = "dd mmm yyyy"
        if i > 1:
            sheet.row_dimensions[i].height = 24
    out = BytesIO()
    workbook.save(out)
    return out.getvalue()


def expense_slip(client):
    today = timezone.localdate()
    return [
        "             EXPENSE VOUCHER",
        "             Accounts payable",
        "=" * 49,
        "Voucher no.    : VCH-402",
        "Voucher date   : " + today.isoformat(),
        "Vendor         : Cedar Print",
        "Vendor bill    : CP-1608",
        "Particulars    : 200 product cards, matte finish",
        "Department     : Marketing",
        "-" * 49,
        "Currency       : " + client.currency,
        "Amount due     : 1460.00",
        "Due date       : " + (today + timedelta(days=10)).isoformat(),
        "Status         : Awaiting payment",
        "=" * 49,
        "Approved by    : Accounts desk",
        "Supporting bill filed with the print order.",
        "",
        NOTICE,
    ]


class Stationery:
    def __init__(self, title):
        self.out = BytesIO()
        self.page = Canvas(self.out, pagesize=A4)
        self.page.setTitle(title)
        self.page.setAuthor("ManageBills sample documents")

    def text(self, x, y, text, size=10, color=NAVY, bold=False, right=False, width=None):
        font = "Helvetica-Bold" if bold else "Helvetica"
        font = face_for(text, font)
        if width:
            size = min(size, size * width / max(1, self.page.stringWidth(text, font, size)))
        self.page.setFont(font, size)
        self.page.setFillColor(HexColor(color))
        draw = self.page.drawRightString if right else self.page.drawString
        draw(x, y, text, shaping=shape(text))

    def rect(self, x, y, w, h, color):
        self.page.setFillColor(HexColor(color))
        self.page.rect(x, y, w, h, fill=1, stroke=0)

    def field(self, x, y, label, value, width=142):
        self.text(x, y, label, 8, MUTED, True)
        self.text(x, y - 20, value, 12, NAVY, True, width=width)

    def finish(self):
        self.rect(42, 59, 511, 0.65, "#c6d4df")
        self.text(42, 39, NOTICE, 8, MUTED, True)
        self.text(553, 39, "Page 1 of 1", 8, MUTED, right=True)
        self.page.save()
        return self.out.getvalue()


def form_pdf(client, voucher=False):
    today = timezone.localdate()
    currency = client.currency
    title = "PAYMENT VOUCHER" if voucher else "SALES INVOICE"
    form = Stationery(title)
    text, rect = form.text, form.rect
    accent = "#814029" if voucher else TEAL
    shade = "#fcf1e9" if voucher else "#e6f4f1"
    rect(0, 833, 595, 9, accent)
    for i, h in enumerate([15, 26, 35]):
        rect(42 + i * 10, 763, 7, h, accent)
    text(82, 777, client.name, 19, NAVY, True, width=242)
    text(82, 761, "Finance and accounts", 10, MUTED)
    text(553, 773, title, 21, NAVY, True, right=True)
    rect(42, 732, 511, 1, "#bfd2d9")
    if voucher:
        form.field(42, 700, "VOUCHER NO.", "PV-1067")
        form.field(224, 700, "PAYMENT DATE", today.strftime("%d %b %Y"))
        form.field(408, 700, "PAID VIA", "Bank transfer")
        form.field(42, 627, "PAID TO", "Marigold Press", 290)
        text(42, 587, "29 Cotton Mill Lane, Pune 411001", 10, MUTED)
        text(42, 570, "Vendor ref.  MP-3176", 10, MUTED)
        form.field(362, 627, "DEBIT ACCOUNT", "Operating expenses", 185)
        text(362, 587, "Credit account   /   Bank", 10, MUTED)
        text(362, 570, "Transfer ref.   BK-074129", 10, MUTED)
        items = [
            ("Catalogue proofing and press setup", 1, "2500"),
            ("Colour test prints", 5, "150"),
        ]
    else:
        form.field(42, 700, "INVOICE NO.", "INV-8801")
        form.field(224, 700, "ISSUE DATE", today.strftime("%d %b %Y"))
        form.field(408, 700, "DUE DATE", (today + timedelta(days=15)).strftime("%d %b %Y"))
        form.field(42, 627, "BILL TO", "Bright Works", 290)
        text(42, 587, "14 Garden Street, Bengaluru 560001", 10, MUTED)
        text(42, 570, "accounts@brightworks.example", 10, MUTED)
        form.field(362, 627, "PURCHASE ORDER", "BW-7421")
        text(362, 587, "Payment terms   /   Net 15 days", 10, MUTED)
        text(362, 570, "Customer ref.   BW-0038", 10, MUTED)
        items = [
            ("Display boards, full colour", 2, "750"),
            ("Countertop product cards", 4, "195"),
            ("Packing and delivery", 1, "300"),
        ]

    rect(42, 501, 511, 33, NAVY)
    for x, heading in [(55, "DESCRIPTION"), (350, "QTY"), (442, "UNIT PRICE"), (539, "AMOUNT")]:
        text(x, 514, heading, 9, "#ffffff", True, right=x > 55)
    total = Decimal(0)
    for i, (name, qty, price) in enumerate(items):
        y = 475 - 40 * i
        rate = Decimal(price)
        total += rate * qty
        text(55, y, name, 11)
        text(350, y, str(qty), 11, right=True)
        text(442, y, f"{rate:,.2f}", 11, right=True)
        text(539, y, f"{qty * rate:,.2f}", 11, right=True)
        rect(42, y - 14, 511, 0.55, "#ccd9e0")
    text(339, 353, "Subtotal", 10, MUTED)
    text(539, 353, f"{total:,.2f}", 11, right=True)
    rect(318, 290, 235, 44, shade)
    text(330, 307, "AMOUNT PAID" if voucher else "AMOUNT DUE", 9, accent, True)
    text(539, 306, f"{currency} {total:,.2f}", 15, accent, True, right=True)

    if voucher:
        text(42, 317, "AMOUNT IN WORDS", 8, MUTED, True)
        text(42, 298, "Three thousand two hundred and fifty only", 10, NAVY)
        text(42, 232, "Payment details", 12, NAVY, True)
        text(
            42,
            211,
            "Full settlement for catalogue proofing and pre-production printing.",
            10,
            MUTED,
        )
        text(
            42, 195, "Vendor bill MP-3176 received and approved on the date of payment.", 10, MUTED
        )
        for x, label in [(42, "Prepared by"), (224, "Authorised by"), (408, "Received by")]:
            rect(x, 119, 142, 0.6, MUTED)
            text(x, 103, label, 9, MUTED)
    else:
        text(42, 229, "Payment instructions", 12, NAVY, True)
        text(
            42,
            207,
            "Please use the invoice number as the reference for your bank transfer.",
            10,
            MUTED,
        )
        text(42, 190, "Send the remittance advice to accounts@studio.example.", 10, MUTED)
        text(42, 116, "Thank you for your business.", 13, accent, True)
    return form.finish()
