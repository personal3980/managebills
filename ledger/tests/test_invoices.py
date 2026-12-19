from datetime import date
from decimal import Decimal
from io import BytesIO

from pypdf import PdfReader

from ledger.models import Dispute, Settlement

from .base import LedgerCase


class InvoiceTests(LedgerCase):
    def setUp(self):
        self.client.force_login(self.user)

    def download(self, bill, day="2024-04-15"):
        response = self.client.get(f"/bills/{bill.pk}/pdf/", {"as_of": day})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.filename = response["Content-Disposition"]
        pdf = PdfReader(BytesIO(response.content))
        return [" ".join(p.extract_text().split()) for p in pdf.pages]

    def test_invoice_uses_recorded_charge_and_reference(self):
        bill = self.bill("INV-1071", description="Studio services", total=20000)
        [text] = self.download(bill)
        self.assertIn("invoice-inv-1071.pdf", self.filename)
        for value in [
            "ISSUED BY North",
            "INVOICE INV-1071",
            "BILL TO Acorn",
            "Issue date 02 Apr 2024",
            "Due date 30 Apr 2024",
            "Payment status Unpaid",
            "Studio services 20,000.00",
            "Twenty thousand rupees only.",
            "Balance due INR 20,000.00",
            "Please quote INV-1071",
        ]:
            self.assertIn(value, text)
        for absent in ["Recurrence", "dispute", "GST", "Demo copy"]:
            self.assertNotIn(absent, text)

    def test_purchase_bill_shows_supplier_and_open_dispute(self):
        bill = self.bill("PO/327", kind="payable", category="expense", recurring="monthly")
        Settlement.objects.create(bill=bill, date=date(2024, 4, 7), amount=20)
        Dispute.objects.create(bill=bill, opened=date(2024, 4, 10), amount=35)
        [text] = self.download(bill)
        self.assertIn("purchase-bill-po327.pdf", self.filename)
        for value in [
            "BILLED TO North",
            "PURCHASE BILL PO/327",
            "SUPPLIER Acorn",
            "Monthly billing",
            "Payment status Disputed",
            "One hundred rupees, ten paise only.",
            "Amount paid 20.00",
            "Balance due INR 80.10",
            "INR 35.00 under dispute",
            "undisputed amount is INR 45.10",
        ]:
            self.assertIn(value, text)
        self.assertNotIn("Payment received", text)

    def test_status_and_instructions_follow_the_snapshot(self):
        bill = self.bill()
        Settlement.objects.create(bill=bill, date=date(2024, 4, 20), amount=25)
        Settlement.objects.create(bill=bill, date=date(2024, 5, 10), amount=Decimal("75.10"))
        for day, status in [
            ("2024-04-20", "Part paid"),
            ("2024-04-30", "Due today"),
            ("2024-05-01", "Overdue"),
        ]:
            [text] = self.download(bill, day)
            self.assertIn(f"Payment status {status}", text)
            self.assertIn("Balance due INR 75.10", text)
        [text] = self.download(bill, "2024-05-10")
        self.assertIn("Payment status Paid in full", text)
        self.assertIn("Balance due INR 0.00", text)
        self.assertNotIn("Please quote", text)

    def test_long_description_continues_without_repeating_totals(self):
        bill = self.bill("X" * 80, description="material " * 330 + "delivery")
        pages = self.download(bill)
        self.assertGreater(len(pages), 1)
        self.assertEqual(sum(p.count("material") for p in pages), 330)
        for n, page in enumerate(pages, 1):
            self.assertIn(f"Page {n} of {len(pages)}", page)
            self.assertIn(bill.number, page.replace(" ", ""))
            self.assertEqual("Invoice total" in page, n == len(pages))
        self.assertIn("delivery", pages[-1])
        self.assertIn("Balance due INR 100.10", pages[-1])
