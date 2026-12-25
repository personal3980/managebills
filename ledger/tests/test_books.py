from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings

from ledger.models import Dispute, JournalEntry, Passage, Settlement
from ledger.services import assistant, books, reports

from .base import LedgerCase


class ReportingTests(LedgerCase):
    def test_as_of_dates_avoid_multiplying_relationships(self):
        bill = self.bill()
        for when in [date(2024, 4, 7), date(2024, 5, 1)]:
            Settlement.objects.create(bill=bill, date=when, amount=10)
            Dispute.objects.create(bill=bill, opened=when, resolved=date(2024, 6, 1), amount=20)
        for when, balance, disputed in [
            (date(2024, 4, 6), "100.10", 0),
            (date(2024, 4, 7), "90.10", 20),
            (date(2024, 5, 2), "80.10", 40),
            (date(2024, 6, 1), "80.10", 0),
        ]:
            row = books.balance_rows(self.team, when).get()
            self.assertEqual(row.balance, Decimal(balance))
            self.assertEqual(row.disputed, disputed)

    def test_reports_and_opening_balances(self):
        self.bill("old", issued=date(2024, 3, 31), total=40)
        self.bill("new", issued=date(2025, 4, 1), due=date(2025, 5, 1), total=700)
        bill = self.bill()
        self.bill("stock", kind="payable", category="purchases", total=70)
        self.bill("rent", kind="payable", category="expense", total=10)
        self.bill("laptop", kind="payable", category="asset", total=60)
        JournalEntry.objects.create(
            client=self.team, date=date(2024, 4, 1), debit="cash", credit="capital", amount=100
        )
        JournalEntry.objects.create(
            client=self.team,
            date=date(2025, 3, 31),
            debit="inventory",
            credit="purchases",
            amount=5,
        )
        Settlement.objects.create(bill=bill, date=date(2024, 5, 1), amount=25)
        Settlement.objects.create(bill=bill, date=date(2025, 4, 1), amount=1)
        start, end, data = reports.statements(self.team, 2024)
        self.assertEqual((start, end), (date(2024, 4, 1), date(2025, 3, 31)))
        self.assertEqual(data["trading"][-1][1], Decimal("35.10"))
        self.assertEqual(data["profit"][-1][1], Decimal("25.10"))
        balance = dict(data["balance"])
        self.assertEqual(balance["Total assets"], balance["Total liabilities and equity"])
        self.assertEqual(balance["Total assets"], Decimal("305.10"))
        self.assertEqual(balance["Cash / (overdraft)"], 125)
        for name in reports.TITLES:
            self.assertTrue(reports.statement_pdf(self.team, name, 2024).startswith(b"%PDF"))

    def test_month_end_recurring(self):
        bill = self.bill(issued=date(2024, 1, 1), due=date(2024, 1, 31), recurring="monthly")
        bill.balance = 0
        self.assertEqual(books.next_due(bill, date(2024, 2, 12)), date(2024, 2, 29))
        self.assertEqual(books.next_due(bill, date(2024, 3, 1)), date(2024, 3, 31))

    def test_payment_and_dispute_workflow(self):
        bill = self.bill()
        self.client.force_login(self.user)
        url = f"/bills/{bill.pk}/update/"
        self.assertEqual(
            self.client.post(url, {"action": "dispute", "amount": 40}).status_code, 200
        )
        for amount in ("-1", "61", "NaN", "2.999"):
            self.assertEqual(
                self.client.post(url, {"action": "pay", "amount": amount}).status_code, 400
            )
        self.client.post(url, {"action": "pay", "amount": "60.10"})
        self.client.post(url, {"action": "resolve"})
        self.client.post(url, {"action": "pay", "amount": "40"})
        self.assertEqual(books.balance_rows(self.team).get().balance, 0)
        self.assertEqual(books.balance_rows(self.team).get().disputed, 0)


@patch("ledger.services.assistant.vectors.search", return_value=[])
class AssistantTests(LedgerCase):
    def test_aggregate_all_show_five(self, search):
        for i in range(9):
            self.bill(str(i))
        search.return_value = ["b888888888"]
        result = assistant.ask(self.team, "What receivables are pending?")
        self.assertIn("900.90 across 9 bills", result["answer"])
        self.assertEqual(len(result["evidence"]), 5)
        self.assertFalse(assistant.ask(self.other, "Receivable?")["evidence"])

    def test_as_of_overdue_and_disputed(self, search):
        bill = self.bill()
        Settlement.objects.create(bill=bill, date=date(2024, 5, 3), amount=30)
        Dispute.objects.create(
            bill=bill, opened=date(2024, 4, 29), resolved=date(2024, 5, 4), amount=25
        )
        self.assertIn("100.10", assistant.ask(self.team, "overdue as of 2024-05-01")["answer"])
        self.assertIn("25.00", assistant.ask(self.team, "disputed as of 2024-05-03")["answer"])
        self.assertFalse(assistant.ask(self.team, "overdue as of 2024-04-30")["evidence"])
        self.assertFalse(assistant.ask(self.team, "disputed as of 2024-05-04")["evidence"])

    def test_period_uses_payment_date(self, search):
        bill = self.bill()
        Settlement.objects.create(bill=bill, date=date(2024, 5, 3), amount=30)
        Settlement.objects.create(bill=bill, date=date(2024, 4, 12), amount=20)
        self.assertIn("30.00", assistant.ask(self.team, "Show payments by month")["answer"])
        self.assertIn("30.00", assistant.ask(self.team, "paid in May 2024")["answer"])
        self.assertIn("20.00", assistant.ask(self.team, "paid by month in 2024")["answer"])

    def test_unrelated_question_retries_and_declines(self, search):
        self.bill()
        result = assistant.ask(self.team, "Who won the World Cup?")
        self.assertEqual(result["attempts"], 2)
        self.assertFalse(result["evidence"])
        self.assertIn("couldn’t find", result["answer"])

    @override_settings(OPENAI_CHAT_API_KEY="mock")
    def test_generated_quote_requires_verbatim_match(self, search):
        note = Passage.objects.create(document=self.doc, text="Order tracking code is XA12.")
        search.return_value = [f"p{note.pk}"]

        def fake(schema, *args, client):
            self.assertEqual(client, self.team)
            return (
                schema(metric="notes")
                if schema == assistant.Plan
                else schema(excerpt="Unsupported answer.")
            )

        with patch.object(assistant.ai, "parse", side_effect=fake):
            result = assistant.ask(self.team, "Tracking code?")
        self.assertNotIn("Unsupported", result["answer"])
        self.assertEqual(result["attempts"], 2)

    @override_settings(OPENAI_CHAT_API_KEY="mock")
    def test_retry_planner(self, search):
        self.bill()
        with patch.object(
            assistant.ai,
            "parse",
            side_effect=[
                assistant.Plan(metric="balance", party="No match"),
                assistant.Plan(metric="balance", party="Acorn"),
            ],
        ):
            result = assistant.ask(self.team, "Acorn balance?")
        self.assertIn("100.10", result["answer"])
        self.assertEqual(result["attempts"], 2)

    def test_recurring_projects_next_payment(self, search):
        self.bill("RENT-1", kind="payable", category="expense", recurring="monthly")
        result = assistant.ask(self.team, "What recurring payments are coming up?")
        self.assertIn("100.10", result["answer"])
        self.assertIn(result["evidence"][0]["next"], result["answer"])

    @override_settings(OPENAI_CHAT_API_KEY="mock")
    def test_retry_keeps_requested_party(self, search):
        self.bill()
        with patch.object(
            assistant.ai,
            "parse",
            side_effect=[
                assistant.Plan(metric="balance", party="Lemon"),
                assistant.Plan(metric="balance"),
            ],
        ):
            result = assistant.ask(self.team, "Lemon balance?")
        self.assertFalse(result["evidence"])

    def test_supporting_pdf_uses_the_chat_snapshot(self, search):
        from io import BytesIO

        from pypdf import PdfReader

        bill = self.bill()
        Settlement.objects.create(bill=bill, date=date(2024, 5, 3), amount=30)
        Settlement.objects.create(bill=bill, date=date(2024, 6, 3), amount=15)
        self.client.force_login(self.user)
        answer = self.client.post("/chat/", {"question": "Overdue as of 2024-05-10"}).json()
        row = answer["evidence"][0]
        self.assertEqual(row["as_of"], "2024-05-10")
        pdf = self.client.get(f"/bills/{row['id']}/pdf/", {"as_of": row["as_of"]})
        text = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
        self.assertIn("2024-05-10", text)
        self.assertIn("70.10", text)
        self.assertNotIn("55.10", text)
