from datetime import date
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from pypdf import PdfReader

from ledger.models import Client, JournalEntry, Settlement
from ledger.services import accounts, books, imports, reports, samples

from .base import LedgerCase


def pdf_text(data):
    doc = PdfReader(BytesIO(data))
    return "\n".join(page.extract_text() for page in doc.pages)


class StatementTests(LedgerCase):
    def test_loss_is_carried_on_the_opposite_side(self):
        self.bill(total=40)
        self.bill("PO-22", kind="payable", category="purchases", total=110)
        rent = self.bill("RENT-1", kind="payable", category="expense", total=20)
        Settlement.objects.create(bill=rent, amount=20, date=date(2024, 4, 11))
        _, _, data = reports.statements(self.team, 2024)
        trading = accounts.account("trading", data)
        profit = accounts.account("profit", data)
        balance = accounts.account("balance", data)
        self.assertIn(("By Gross loss c/d", 70), trading.credit)
        self.assertIn(("To Gross loss b/d", 70), profit.debit)
        self.assertIn(("By Net loss transferred to Capital A/c", 90), profit.credit)
        self.assertIn(("Less net loss", -90), balance.credit)
        self.assertIn(("Bank overdraft", 20), balance.credit)
        self.assertEqual([trading.total, profit.total, balance.total], [110, 90, 40])
        self.assertEqual(dict(data["balance"])["Total assets"], balance.total)
        self.assertIn("(90.00)", pdf_text(reports.statement_pdf(self.team, "balance", 2024)))

    def test_stock_adjustments_are_not_counted_twice(self):
        self.bill(total=500)
        self.bill("PO-1", kind="payable", category="purchases", total=200)
        for when, debit, credit, amount in [
            (date(2024, 3, 31), "inventory", "capital", 60),
            (date(2024, 4, 1), "purchases", "inventory", 60),
            (date(2025, 3, 31), "inventory", "purchases", 110),
        ]:
            JournalEntry.objects.create(
                client=self.team, date=when, debit=debit, credit=credit, amount=amount
            )
        _, _, data = reports.statements(self.team, 2024)
        trading = accounts.account("trading", data)
        self.assertEqual(
            dict(trading.debit),
            {"To Opening stock": 60, "To Purchases": 200, "To Gross profit c/d": 350},
        )
        self.assertEqual(dict(trading.credit), {"By Sales": 500, "By Closing stock": 110})
        self.assertEqual(trading.total, 610)
        self.assertEqual(accounts.account("profit", data).total, 350)
        self.assertEqual(accounts.account("balance", data).total, 610)

    def test_zero_balance_and_currency_grouping(self):
        self.assertEqual(accounts.money(Decimal("12345678.90"), "INR"), "1,23,45,678.90")
        self.assertEqual(accounts.money(Decimal("12345678.90"), "USD"), "12,345,678.90")
        for kind in reports.TITLES:
            text = pdf_text(reports.statement_pdf(self.team, kind, 2025))
            self.assertIn("Dr.", text)
            self.assertIn("Cr.", text)
            self.assertEqual(text.count("Total 0.00"), 2)
            self.assertIn("31 March 2026", text)


@patch("django.utils.timezone.localdate", return_value=date(2026, 12, 19))
@patch("ledger.services.vectors.sync", return_value=True)
@override_settings(SHOW_SAMPLE_FILES=True)
class SampleTests(LedgerCase):
    def upload_samples(self, team):
        for kind, filename, _, _ in samples.FILES:
            sample = self.client.get(f"/samples/{kind}/")
            self.assertEqual(sample.status_code, 200)
            self.assertIn(filename, sample["Content-Disposition"])
            result = self.client.post(
                "/upload/", {"file": SimpleUploadedFile(filename, sample.content)}
            )
            self.assertEqual(result.status_code, 200, result.content)
            self.assertEqual(result.json()["bills"], {"xlsx": 4, "csv": 3}.get(kind, 1))
        bills = books.balance_rows(team)
        self.assertEqual(bills.get(number="INV-8801").balance, 2580)
        self.assertEqual(bills.get(number="PV-1067").paid, 3250)
        self.assertEqual(bills.get(number="PV-1067").balance, 0)
        self.assertEqual(bills.get(number="VCH-402").balance, 1460)
        self.assertEqual(bills.get(number="PO-1638").disputed, 560)
        self.assertEqual(str(bills.get(number="PO-1638").issued_time), "11:15:00")
        self.assertEqual(str(bills.get(number="SI-8401").settlements.get().time), "14:08:20")
        self.assertEqual(bills.get(number="SI-2514").balance, 22450)
        self.assertEqual(bills.get(number="RE-0612").recurring, "monthly")

    def test_guest_and_owner_can_each_import_all_five_documents(self, sync, day):
        self.client.post("/demo/")
        guest = Client.objects.get(pk=self.client.session["demo_id"])
        self.upload_samples(guest)
        self.client.post("/logout/")
        self.client.force_login(self.user)
        self.upload_samples(self.team)
        self.assertEqual(books.balance_rows(guest).count(), 70)
        self.assertEqual(books.balance_rows(self.team).count(), 10)
        self.assertEqual(sync.call_count, 11)
        for kind, total in [
            ("trading", "51,830.00"),
            ("profit", "28,570.00"),
            ("balance", "44,880.00"),
        ]:
            response = self.client.get(f"/reports/2026/{kind}/")
            text = pdf_text(response.content)
            self.assertIn("North", text)
            self.assertEqual(text.count("Total " + total), 2)
            if kind == "profit":
                self.assertIn("9,910.00", text)
                self.assertIn("Eastgate Offices", text)

    @override_settings(OPENAI_CHAT_API_KEY="test")
    def test_known_samples_keep_exact_amounts_with_provider_enabled(self, sync, day):
        self.team.currency = "USD"
        self.team.save()
        self.client.force_login(self.user)
        with patch("ledger.services.ai.parse", side_effect=AssertionError("Unexpected extraction")):
            self.upload_samples(self.team)
        self.assertEqual(sync.call_count, 5)

    def test_altered_line_or_final_amount_fails(self, sync, day):
        data = samples.form_pdf(self.team)
        chunk = next(imports.read_chunks("unrelated-name.pdf", data))
        for invalid in (
            chunk.text.replace("1,500.00", "1,550.00"),
            chunk.text.replace("INR 2,580.00", "INR 1,000.00"),
        ):
            with self.assertRaises(imports.ImportIssue):
                imports.printed_form(invalid)
