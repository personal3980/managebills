import csv
from datetime import date, datetime, time
from decimal import Decimal
from io import BytesIO, StringIO
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook
from pypdf import PdfReader

from ledger.models import Bill, Dispute, JournalEntry, Settlement
from ledger.services import reports

from .base import LedgerCase


class RegisterTests(LedgerCase):
    def setUp(self):
        self.client.force_login(self.user)

    def csv(self, kind="journal", year=2024):
        response = self.client.get(f"/reports/{year}/{kind}/csv/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        self.assertIn(f"{kind}-{year}.csv", response["Content-Disposition"])
        self.assertIn("no-store", response["Cache-Control"])
        return list(csv.DictReader(StringIO(response.content.decode("utf-8-sig"))))

    def pages(self, kind):
        response = self.client.get(f"/reports/2024/{kind}/")
        self.assertEqual(response.status_code, 200)
        pdf = PdfReader(BytesIO(response.content))
        return [" ".join(p.extract_text().split()) for p in pdf.pages]

    def test_separate_receipts_and_payments_reconcile_in_both_formats(self):
        day = date(2024, 4, 2)
        sale = self.bill(issued_time=time(9, 1, 12))
        buy = self.bill(
            "PUR-2", kind="payable", category="purchases", total=50, issued_time=time(8)
        )
        for bill, amount, hour in [(sale, 10, 13), (sale, 20, 11), (buy, 50, 12)]:
            Settlement.objects.create(bill=bill, amount=amount, date=day, time=time(hour))
        Dispute.objects.create(bill=sale, opened=day, amount=5)
        rows = self.csv()
        self.assertEqual(
            [r["Type"] for r in rows], ["Bill", "Invoice", "Receipt", "Payment", "Receipt"]
        )
        self.assertEqual(
            [r["Time"] for r in rows], ["08:00:00", "09:01:12", "11:00:00", "12:00:00", "13:00:00"]
        )
        self.assertEqual(
            [(r["Debit account"], r["Credit account"]) for r in rows],
            [
                ("Purchases", "Payables"),
                ("Receivables", "Sales"),
                ("Cash and bank", "Receivables"),
                ("Payables", "Cash and bank"),
                ("Cash and bank", "Receivables"),
            ],
        )
        self.assertTrue(all(r["Debit"] == r["Credit"] for r in rows))
        self.assertEqual(sum(Decimal(r["Debit"]) for r in rows), Decimal("230.10"))
        [page] = self.pages("journal")
        self.assertEqual(page.count("INV-101"), 3)
        self.assertIn("Total posted 230.10 230.10", page)
        for r in rows:
            self.assertIn(r["Time"], page)
        for kind in ("trading", "profit", "balance"):
            summary, detail = self.pages(kind)
            self.assertIn("Dr.", summary)
            self.assertIn("Cr.", summary)
            self.assertIn("02 Apr 2024", detail)
            self.assertIn("09:01:12", detail)
            count = 5 if kind == "balance" else 2
            self.assertEqual(len(self.csv(kind)), count)
            self.assertIn(f"{count} entries", detail)

    def test_opening_balances_prior_invoice_payment_and_year_end(self):
        self.team.fiscal_month = 7
        self.team.save()
        old = self.bill("OLD", total=45)
        Settlement.objects.create(bill=old, date=date(2024, 7, 1), amount=15)
        Settlement.objects.create(bill=old, date=date(2025, 7, 1), amount=10)
        JournalEntry.objects.create(
            client=self.team,
            date=date(2025, 6, 30),
            time=time(23, 59, 59),
            debit="expense",
            credit="cash",
            amount=8,
            memo="Closing rent",
        )
        self.bill("FUTURE", issued=date(2025, 7, 1), due=date(2025, 7, 2))
        self.assertEqual(self.csv("trading"), [])
        [expense] = self.csv("profit")
        self.assertEqual(expense["Party or memo"], "Closing rent")
        self.assertEqual(expense["Time"], "23:59:59")
        [receipt, adjustment] = self.csv()
        self.assertEqual(receipt["Debit"], "15.00")
        self.assertEqual(receipt["Time"], "")
        self.assertEqual(adjustment, expense)
        opening1, opening2, *current = self.csv("balance")
        self.assertEqual(current, [receipt, adjustment])
        self.assertEqual(opening1["Credit account"], "Retained earnings")
        self.assertEqual(opening2["Debit account"], "Receivables")
        self.assertEqual(opening1["Credit"], opening2["Debit"])
        self.assertEqual(opening1["Credit"], "45.00")
        summary, page = self.pages("balance")
        self.assertIn("37.00", summary)
        self.assertIn("Balance brought forward", page)
        self.assertNotIn("FUTURE", page)
        self.assertIn("Closing rent", page)

    def test_multipage_supplier_detail_never_collapses_or_truncates_entries(self):
        for n in range(23):
            self.bill(f"RENT-{n:03}", kind="payable", category="expense", total=10)
        self.bill("Z" * 80, kind="payable", category="expense", total=1)
        summary, *pages = self.pages("profit")
        self.assertEqual(len(pages), 3)
        self.assertIn("231.00", summary)
        for n, page in enumerate(pages, 2):
            self.assertIn(f"{n} of 4", page)
            self.assertIn("DATE / TIME", page)
            self.assertEqual("Total posted" in page, n == 4)
        text = " ".join(pages)
        self.assertEqual(text.count("RENT-"), 23)
        self.assertIn("Z" * 80, text.replace(" ", ""))
        self.assertIn("Total posted 231.00 231.00", text)

    def test_empty_year_ownership_and_downloads(self):
        JournalEntry.objects.create(
            client=self.other,
            date=date(2024, 5, 1),
            debit="cash",
            credit="capital",
            amount=220,
            memo="Not for North",
        )
        self.doc.client = self.other
        self.doc.save()
        bill = self.bill()
        Settlement.objects.create(bill=bill, date=bill.issued, amount=20)
        for kind in reports.EXPORTS:
            self.assertEqual(self.csv(kind), [])
            self.assertNotIn("Not for North", " ".join(self.pages(kind)))
        self.assertIn("No entries", self.pages("journal")[0])
        self.assertEqual(self.client.get("/reports/2024/invalid/csv/").status_code, 404)
        self.client.logout()
        for suffix in ["", "csv/"]:
            self.assertEqual(self.client.get("/reports/2024/journal/" + suffix).status_code, 302)

    def test_csv_literals_and_missing_time_are_preserved(self):
        self.party.name = "  =1+2"
        self.party.save()
        self.bill("+555")
        JournalEntry.objects.create(
            client=self.team,
            date=date(2024, 4, 3),
            time=time.min,
            debit="cash",
            credit="capital",
            amount=50,
            memo='Capital, "Owner"',
        )
        bill, capital = self.csv()
        self.assertEqual(bill["Reference"], "'+555")
        self.assertEqual(bill["Party or memo"], "'  =1+2")
        self.assertEqual(bill["Time"], "")
        self.assertEqual(capital["Time"], "00:00:00")
        self.assertEqual(capital["Party or memo"], 'Capital, "Owner"')
        self.assertIn("—", self.pages("journal")[0])

    @patch("ledger.services.vectors.sync", return_value=True)
    def test_time_import_csv_excel_and_local_payment(self, sync):
        header = [
            "number",
            "party",
            "kind",
            "issued",
            "due",
            "total",
            "currency",
            "paid",
            "paid_on",
        ]
        csv_data = (
            ",".join(header)
            + ",payment time\nCSV,A,receivable,2024-04-01T09:11:12,2024-04-10,50,INR,10,2024-04-01,10:22:33"
        )
        book = Workbook()
        book.active.append(header)
        book.active.append(
            [
                "XLSX",
                "B",
                "payable",
                datetime(2024, 4, 2, 10, 11),
                date(2024, 4, 5),
                22,
                "INR",
                10,
                datetime(2024, 4, 2, 17, 0),
            ]
        )
        out = BytesIO()
        book.save(out)
        for name, data in [("a.csv", csv_data.encode()), ("b.xlsx", out.getvalue())]:
            result = self.client.post("/upload/", {"file": SimpleUploadedFile(name, data)})
            self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(
            [r["Time"] for r in self.csv()], ["09:11:12", "10:22:33", "10:11:00", "17:00:00"]
        )
        bill = Bill.objects.get(number="CSV")
        response = self.client.post(
            f"/bills/{bill.pk}/update/", {"action": "pay", "amount": "2.50"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(bill.settlements.get(amount=Decimal("2.50")).time)
