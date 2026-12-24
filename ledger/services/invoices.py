"""Print-ready sales invoices and supplier bill copies, based on a ledger snapshot."""

from decimal import Decimal
from io import BytesIO
from pathlib import Path

from num2words import num2words
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .accounts import money
from .books import bill_status
from .fonts import face_for, shape

REGULAR, BOLD = "InvoiceText", "InvoiceBold"
FONTS = Path(__file__).resolve().parent.parent / "fonts" / "inter"
for face, weight in [(REGULAR, 400), (BOLD, 700)]:
    pdfmetrics.registerFont(TTFont(face, str(FONTS / f"Inter-{weight}.ttf")))

WIDTH, HEIGHT = A4
LEFT, RIGHT = 42, WIDTH - 42
INK, MUTED, LINE = "#132f49", "#546b7d", "#d3dfe5"
TEAL, PALE = "#006f67", "#e3f4ef"


def amount_words(total, currency):
    """Use decimal strings so converting the amount cannot round away a cent."""
    lang = "en_IN" if currency == "INR" else "en"
    try:
        words = num2words(f"{total:.2f}", lang=lang, to="currency", currency=currency)
    except (OverflowError, NotImplementedError, KeyError, IndexError):
        major, minor = divmod(int(total * 100), 100)
        unit = {"AED": "dirhams", "JPY": "yen", "CHF": "Swiss francs", "INR": "rupees"}.get(
            currency, currency
        )
        fraction = {"AED": "fils", "CHF": "centimes", "INR": "paise"}.get(currency, "hundredths")
        result = num2words(major).capitalize() + " " + unit
        if minor:
            result += ", " + num2words(minor) + " " + fraction
        return result + " only."
    if total == int(total):
        words = words.rsplit(", ", 1)[0]
    return words.capitalize() + " only."


def wrap(text, width, size, face=REGULAR):
    """Wrap free text and long references to their actual printed widths."""
    face = face_for(str(text), face)
    lines = []
    for line in simpleSplit(str(text).replace("₹", "INR "), face, size, width):
        while pdfmetrics.stringWidth(line, face, size) > width:
            cut = 1
            while cut < len(line) and pdfmetrics.stringWidth(line[: cut + 1], face, size) <= width:
                cut += 1
            lines.append(line[:cut])
            line = line[cut:]
        lines.append(line)
    return lines


def header_field(value, width, size):
    # Bound even unusually long names without truncating a name or bill number.
    value = " ".join(value.split())
    while size > 8:
        lines = wrap(value, width, size, BOLD)
        if len(lines) <= 5:
            return lines, size
        size -= 1
    return wrap(value, width, size, BOLD), size


def render(client, bill, as_of):
    sale = bill.kind == "receivable"
    currency = client.currency
    title = "INVOICE" if sale else "PURCHASE BILL"
    counterpart = "BILL TO" if sale else "SUPPLIER"
    business_role = "ISSUED BY" if sale else "BILLED TO"
    total_label = "Invoice total" if sale else "Bill total"
    if "voucher" in bill.source_type:
        title = bill.source_type.upper().replace("_", " ")
        total_label = "Voucher total"
    if bill.source_type in ("receipt_voucher", "payment_voucher"):
        business_role = "RECEIVED BY" if sale else "PAID BY"
        counterpart = "RECEIVED FROM" if sale else "PAID TO"
    business = " ".join(client.name.split())
    initials = "".join(part[0] for part in business.split()[:2]).upper()
    state = bill_status(bill, as_of)
    state = {"Pending": "Unpaid", "Paid": "Paid in full", "Partial": "Part paid"}.get(state, state)
    accent, tint = (TEAL, PALE) if sale else ("#684990", "#f0ecfa")

    def amount(n):
        return money(n, currency)

    buf = BytesIO()
    pdf = Canvas(buf, pagesize=A4)
    pdf.setTitle(f"{title.title()} {bill.number} - {business}")
    pdf.setAuthor(business)

    def text(x, y, value, size=10, face=REGULAR, color=INK, right=False, limit=None):
        face = face_for(value, face)
        if limit:
            size = min(size, size * limit / max(1, pdfmetrics.stringWidth(value, face, size)))
        pdf.setFont(face, size)
        pdf.setFillColor(HexColor(color))
        draw = pdf.drawRightString if right else pdf.drawString
        draw(x, HEIGHT - y, value, shaping=shape(value))

    def bar(x, y, w, h, color):
        pdf.setFillColor(HexColor(color))
        pdf.rect(x, HEIGHT - y - h, w, h, fill=True, stroke=False)

    def label(x, y, value):
        text(x, y, value, 8.5, BOLD, MUTED)

    # Body text flows onto continuation sheets. Keep the totals together on the final page.
    brand, brand_size = header_field(business, 224, 15)
    reference, ref_size = header_field(bill.number, 196, 12)
    party, party_size = header_field(bill.party.name, 258, 16)
    description = wrap(bill.description.strip() or bill.get_category_display(), 309, 11)
    items = list(bill.lines.order_by("pk"))
    if items:
        description = []
        for n, item in enumerate(items, 1):
            for j, part in enumerate(wrap(item.description, 182, 10)):
                description.append(
                    (
                        str(n).zfill(2) if not j else "",
                        part,
                        f"{item.quantity.normalize():f}" if not j else "",
                        (
                            amount(item.rate)
                            if item.rate == item.rate.quantize(Decimal(".01"))
                            else f"{item.rate:f}"
                        )
                        if not j
                        else "",
                        amount(item.amount) if not j else "",
                    )
                )
        for key, value in [("Discount", -bill.discount), ("Tax", bill.tax)]:
            if value:
                description.append(("", key, "", "", amount(value)))
    header_end = max(105, 76 + len(brand) * (brand_size + 4), 84 + len(reference) * (ref_size + 4))
    table_top = header_end + max(141, 95 + len(party) * (party_size + 4))
    row_top = table_top + 33
    last_capacity = max(1, int((HEIGHT - row_top - 376) // 16))
    full_capacity = max(1, int((HEIGHT - row_top - 148) // 16))
    sheets = []
    while len(description) > last_capacity:
        count = min(full_capacity, len(description) - min(4, last_capacity))
        sheets.append(description[:count])
        description = description[count:]
    sheets.append(description)

    for page_number, lines in enumerate(sheets, 1):
        final = page_number == len(sheets)
        bar(0, 0, WIDTH, 6, INK)
        bar(0, 0, 163, 6, accent)
        bar(LEFT, 40, 42, 42, accent)
        text(
            LEFT + 21 - pdfmetrics.stringWidth(initials, BOLD, 15) / 2,
            67,
            initials,
            15,
            BOLD,
            "#ffffff",
        )
        label(96, 51, business_role)
        for i, line in enumerate(brand):
            text(96, 73 + i * (brand_size + 4), line, brand_size, BOLD)
        text(RIGHT, 61, title, 26, BOLD, right=True, limit=225)
        for i, line in enumerate(reference):
            text(RIGHT, 82 + i * (ref_size + 4), line, ref_size, BOLD, accent, right=True)
        bar(LEFT, header_end, RIGHT - LEFT, 1, LINE)

        label(LEFT, header_end + 36, counterpart)
        for i, line in enumerate(party):
            text(LEFT, header_end + 62 + i * (party_size + 4), line, party_size, BOLD)
        if bill.recurring != "none":
            text(
                LEFT,
                header_end + 70 + (party_size + 4) * len(party),
                bill.get_recurring_display() + " billing",
                10,
                REGULAR,
                MUTED,
            )

        second_date = ("Due date", bill.due.strftime("%d %b %Y"))
        if (
            bill.source_type.endswith("_voucher")
            and bill.issued_time
            and bill.issued == bill.due
            and not bill.balance
        ):
            second_date = ("Issue time", bill.issued_time.strftime("%H:%M:%S"))
        for i, (key, value) in enumerate(
            [
                ("Issue date", bill.issued.strftime("%d %b %Y")),
                second_date,
                ("Payment status", state),
            ]
        ):
            top = header_end + 37 + i * 23
            text(331, top, key, 10, REGULAR, MUTED)
            color = "#ad4933" if state in ("Overdue", "Disputed") else accent
            text(RIGHT, top, value, 10, BOLD, color if i == 2 else INK, right=True)

        bar(LEFT, table_top, RIGHT - LEFT, 33, INK)
        text(LEFT + 13, table_top + 21, "NO.", 8.5, BOLD, "#ffffff")
        text(LEFT + 57, table_top + 21, "DESCRIPTION", 8.5, BOLD, "#ffffff")
        text(RIGHT - 13, table_top + 21, f"AMOUNT ({currency})", 8.5, BOLD, "#ffffff", right=True)
        if items:
            text(326, table_top + 21, "QTY", 8.5, BOLD, "#ffffff", right=True)
            text(419, table_top + 21, "UNIT PRICE", 8.5, BOLD, "#ffffff", right=True)
            for i, (n, part, qty, price, value) in enumerate(lines):
                y = row_top + 27 + i * 16
                text(LEFT + 13, y, n, 9, REGULAR, MUTED, limit=30)
                text(LEFT + 57, y, part, 10)
                text(326, y, qty, 10, right=True, limit=40)
                text(419, y, price, 10, right=True, limit=85)
                text(RIGHT - 13, y, value, 10, BOLD, right=True, limit=110)
        else:
            text(LEFT + 13, row_top + 27, "01" if page_number == 1 else "Cont.", 10, REGULAR, MUTED)
            for i, line in enumerate(lines):
                text(LEFT + 57, row_top + 27 + i * 16, line, 11)
            if final:
                text(RIGHT - 13, row_top + 27, amount(bill.total), 11, BOLD, right=True, limit=123)
        end = row_top + max(65, 34 + 16 * len(lines))
        bar(LEFT, end, RIGHT - LEFT, 0.8, LINE)

        if final:
            words = amount_words(bill.total, currency)
            if words:
                label(LEFT, end + 33, "TOTAL IN WORDS")
                for i, line in enumerate(wrap(words, 212, 10)):
                    text(LEFT, end + 53 + i * 14, line)
            for offset, key, value in [
                (33, total_label, bill.total),
                (58, "Payment received" if sale else "Amount paid", bill.paid),
            ]:
                text(302, end + offset, key, 10, REGULAR, MUTED)
                text(RIGHT - 13, end + offset, amount(value), 10, BOLD, right=True, limit=120)
            bar(289, end + 76, RIGHT - 289, 46, tint)
            text(302, end + 104, "Balance due", 11, BOLD, accent)
            text(
                RIGHT - 13,
                end + 105,
                f"{currency} {amount(bill.balance)}",
                15,
                BOLD,
                accent,
                right=True,
                limit=151,
            )

            note_y = max(end + 166, 555)
            if bill.disputed:
                note = f"The balance includes {currency} {amount(bill.disputed)} under dispute. The undisputed amount is {currency} {amount(bill.balance - bill.disputed)}."
            elif not bill.balance:
                note = (
                    "This invoice has been paid in full."
                    if sale
                    else "This supplier bill has been paid in full."
                )
            elif sale:
                note = f"Please quote {bill.number} as the payment reference."
            else:
                note = f"Use supplier reference {bill.number} when recording payment."
            if "voucher" in bill.source_type and not bill.balance:
                note = "Payment recorded in full."
            if bill.reference:
                text(LEFT, note_y - 19, "Reference · " + bill.reference, 10, BOLD, limit=495)
            label(LEFT, note_y, "PAYMENT DETAILS")
            for i, line in enumerate(wrap(note, 251, 10)):
                text(LEFT, note_y + 21 + i * 15, line)
            signature_y = HEIGHT - 147
            bar(RIGHT - 177, signature_y, 177, 0.75, MUTED)
            text(
                RIGHT - 177,
                signature_y + 17,
                "Authorised signatory" if sale else "Reviewed by",
                9,
                REGULAR,
                MUTED,
            )
            if sale:
                text(LEFT, HEIGHT - 107, "Thank you for your business.", 12, BOLD, accent)
        else:
            text(LEFT, end + 23, "Description continued on the next page", 9, REGULAR, MUTED)
        bar(LEFT, HEIGHT - 63, RIGHT - LEFT, 0.8, LINE)
        origin = "Demo copy" if client.demo_until else "Reconstructed ledger copy"
        text(
            LEFT,
            HEIGHT - 40,
            f"{origin}   /   Balance as of {as_of.isoformat()}",
            8.5,
            REGULAR,
            MUTED,
        )
        text(
            RIGHT,
            HEIGHT - 40,
            f"Page {page_number} of {len(sheets)}",
            8.5,
            REGULAR,
            MUTED,
            right=True,
        )
        pdf.showPage()
    pdf.save()
    return buf.getvalue()
