import csv
from datetime import time, timedelta
from decimal import Decimal
from io import BytesIO, StringIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as Browser
from django.test import override_settings
from django.utils import timezone
from openai import OpenAI
from pypdf import PdfReader

from ledger.models import Bill, Client, Settlement
from ledger.services import ai, books, entries, reports, vectors

from .base import LedgerCase


class AssistantEntryTests(LedgerCase):
    def setUp(self):
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(self.settings(CHROMA_PATH=directory.name))

    def draft(self, text):
        response = self.client.post("/chat/", {"question": text})
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["draft"]

    def save(self, draft, **fields):
        return self.client.post("/chat/", {"action": "save", "draft_id": draft["id"], **fields})

    def test_expense_review_edit_save_followup_and_repeat(self):
        draft = self.draft("I spent ₹1,250.75 at Cafe Sage for lunch yesterday")
        self.assertEqual(draft["amount"], "1250.75")
        self.assertEqual(draft["description"], "lunch")
        self.assertEqual(draft["party"], "Cafe Sage")
        self.assertEqual(draft["day"], str(self.today - timedelta(days=1)))
        self.assertEqual(self.client.get("/").context["draft"], draft)
        self.assertFalse(Bill.objects.exists())

        result = self.save(draft, amount="250", clock="12:15").json()
        self.assertTrue(result["saved"] and result["indexed"])
        bill = books.balance_rows(self.team).get()
        self.assertEqual(result["evidence"][0]["id"], bill.pk)
        self.assertEqual(bill.total, Decimal("250"))
        self.assertEqual(bill.balance, 0)
        self.assertEqual(bill.source_type, "payment_voucher")
        self.assertEqual(bill.kind, "payable")
        self.assertEqual(bill.document.strategy, "assistant")
        payment = Settlement.objects.get(bill=bill)
        self.assertEqual(payment.date, bill.issued)
        self.assertEqual(payment.time, time(12, 15))
        self.assertEqual(payment.time, bill.issued_time)
        self.assertEqual(payment.amount, bill.total)
        self.assertTrue(self.save(draft).json()["saved"])
        self.assertEqual(Bill.objects.count(), 1)
        self.assertEqual(Settlement.objects.count(), 1)
        self.assertEqual(vectors.search(self.team, "lunch"), [f"b{bill.pk}"])
        self.assertEqual(vectors.search(self.other, "lunch"), [])
        self.assertFalse(books.balance_rows(self.other).exists())
        self.assertIsNone(self.client.get("/").context["draft"])

        self.save(self.draft("Spent 55 on tea yesterday"))
        reply = self.client.post(
            "/chat/", {"question": "How much did I spend on lunch yesterday?"}
        ).json()
        self.assertIn("250.00", reply["answer"])
        self.assertEqual([b["id"] for b in reply["evidence"]], [bill.pk])

    def test_income_is_a_receipt_with_a_pdf_and_balanced_accounts(self):
        draft = self.draft("Received Rs. 5,000 from Mira for consulting.")
        self.assertEqual(draft["category"], "income")
        self.assertEqual(draft["party"], "Mira")
        result = self.save(draft, amount="5200.50").json()
        self.assertIn("Income saved", result["answer"])
        bill = books.balance_rows(self.team).get()
        self.assertEqual(bill.source_type, "receipt_voucher")
        self.assertEqual(bill.balance, 0)
        self.assertEqual(bill.party.name, "Mira")
        pdf = self.client.get(f"/bills/{bill.pk}/pdf/")
        page = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
        for label in ("RECEIPT VOUCHER", "RECEIVED FROM", "Mira", "consulting", "5,200.50"):
            self.assertIn(label, page)
        self.save(self.draft("I paid 200 for travel"))
        data = reports.for_period(self.team, self.today, self.today)[2]
        profit, balance = dict(data["profit"]), dict(data["balance"])
        self.assertEqual(profit["Operating expenses"], Decimal("200"))
        self.assertEqual(profit["Other income"], Decimal("5200.50"))
        self.assertEqual(profit["Net profit / (loss)"], Decimal("5000.50"))
        self.assertEqual(balance["Cash / (overdraft)"], Decimal("5000.50"))
        self.assertEqual(balance["Accounts receivable"], 0)
        self.assertEqual(balance["Accounts payable"], 0)
        self.assertEqual(balance["Total assets"], balance["Total liabilities and equity"])
        year = self.today.year - int(self.today.month < self.team.fiscal_month)
        register = self.client.get(f"/reports/{year}/journal/csv/").content.decode("utf-8-sig")
        self.assertIn("Mira · consulting", register)
        self.assertIn("travel", register)
        answer = self.client.post("/chat/", {"question": "How much did I earn today?"})
        self.assertIn("5,200.50", answer.json()["answer"])
        received = self.client.post("/chat/", {"question": "How much did I receive from Mira?"})
        self.assertIn("5,200.50", received.json()["answer"])
        lookup = self.client.post("/chat/", {"question": f"Show {bill.number}"})
        self.assertEqual(lookup.json()["evidence"][0]["id"], bill.pk)

    def test_widest_generated_voucher_reference_stays_on_one_line(self):
        with patch("ledger.services.entries.uuid4") as new_id:
            new_id.return_value.hex = "a" * 32
            self.save(self.draft("Received ₹5000 from Meera for consulting"))
        year = self.today.year - int(self.today.month < self.team.fiscal_month)
        pdf = self.client.get(f"/reports/{year}/journal/")
        text = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
        self.assertEqual(text.count("RCV-AAAAAAAAAAAA"), 2)

    def test_settled_entries_across_all_report_downloads(self):
        self.save(self.draft("Spent ₹250 on lunch"), clock="00:00")
        self.save(self.draft("Received ₹5000 from Meera for consulting"), clock="00:00")
        year = self.today.year - int(self.today.month < self.team.fiscal_month)
        vouchers = ["Payment voucher", "Receipt voucher"]
        all_types = vouchers + ["Payment", "Receipt"]
        for kind, expected in {
            "trading": [],
            "profit": vouchers,
            "balance": all_types,
            "journal": all_types,
        }.items():
            with self.subTest(kind=kind):
                url = f"/reports/{year}/{kind}/"
                raw = self.client.get(url + "csv/").content.decode("utf-8-sig")
                rows = list(csv.DictReader(StringIO(raw)))
                self.assertCountEqual([r["Type"] for r in rows], expected)
                pdf = PdfReader(BytesIO(self.client.get(url).content))
                text = " ".join(" ".join(p.extract_text().split()) for p in pdf.pages)
                for row in rows:
                    self.assertEqual(row["Time"], "00:00:00")
                    self.assertEqual(row["Debit"], row["Credit"])
                    self.assertIn(f"{row['Reference']} {row['Type']} {row['Party or memo']}", text)
                if kind == "trading":
                    self.assertNotIn("Lunch", text)
                    self.assertNotIn("Consulting", text)
                if kind in ("profit", "balance"):
                    self.assertIn("4,750.00", text)
        for bill in Bill.objects.all():
            voucher = self.client.get(f"/bills/{bill.pk}/pdf/")
            page = PdfReader(BytesIO(voucher.content)).pages[0].extract_text()
            self.assertIn("00:00:00", page)

    def test_common_spoken_phrases(self):
        for text, category, description, party in [
            ("I made a payment of ₹250 to Raj for petrol", "expense", "petrol", "Raj"),
            ("I got paid 250 for design", "income", "design", ""),
            ("Bought coffee for 250 at Cafe Sage", "expense", "coffee", "Cafe Sage"),
            ("I have spent 250 by card for dinner", "expense", "dinner", ""),
            ("I received salary of 250 from Mira", "income", "salary", "Mira"),
            ("Add an expense of Rs. 250 for groceries", "expense", "groceries", ""),
        ]:
            with self.subTest(text=text):
                draft = self.draft(text)
                self.assertEqual(draft["category"], category)
                self.assertEqual(draft["description"], description)
                self.assertEqual(draft["party"], party)
        draft = self.draft("I spent 250 rupees yesterday at 4 p.m. on snacks.")
        self.assertEqual(draft["description"], "snacks")
        self.assertEqual(draft["clock"], "16:00:00")
        self.assertFalse(Bill.objects.exists())

    def test_cancellation_stale_tabs_and_expiry_cannot_save(self):
        first = self.draft("Paid 20 for parking")
        second = self.draft("Paid 30 for coffee")
        self.assertEqual(self.save(first).status_code, 409)
        self.client.post("/chat/", {"action": "cancel", "draft_id": second["id"]})
        self.assertEqual(self.save(second).status_code, 409)
        last = self.draft("Salary 55,000")
        session = self.client.session
        session["thread"]["draft"]["created"] -= 901
        session.save()
        self.assertEqual(self.save(last).status_code, 409)
        self.assertFalse(Bill.objects.exists())

    def test_draft_is_bound_to_session_and_active_workspace(self):
        draft = self.draft("I received 1,25,000 from Acorn")
        other = Browser()
        post = {"action": "save", "draft_id": draft["id"]}
        self.assertEqual(other.post("/chat/", post).status_code, 403)
        other.force_login(self.user)
        self.assertEqual(other.post("/chat/", post).status_code, 409)
        Client.objects.filter(pk=self.team.pk).update(active=False, owner=None)
        self.assertEqual(self.save(draft).status_code, 403)
        Client.objects.filter(pk=self.other.pk).update(owner=self.user)
        self.assertEqual(self.save(draft).status_code, 409)
        self.assertFalse(Bill.objects.exists())

    def test_demo_entries_and_expiry(self):
        demo = Client.objects.create(name="Demo", demo_until=timezone.now() + timedelta(minutes=10))
        self.client.logout()
        session = self.client.session
        session["demo_id"] = demo.pk
        session.save()
        self.assertTrue(
            self.save(self.draft("Spent 40 on tea"), client=self.team.pk).json()["saved"]
        )
        self.assertEqual(Bill.objects.get().document.client, demo)
        draft = self.draft("Earned 200 for tutoring")
        Client.objects.filter(pk=demo.pk).update(demo_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.save(draft).status_code, 403)
        self.assertFalse(books.balance_rows(self.team).exists())

    def test_invalid_edits_and_closed_period(self):
        draft = self.draft("Log expense of 500 for petrol")
        for changes in [
            {"amount": "0"},
            {"amount": "-200"},
            {"amount": "1.234"},
            {"amount": "NaN"},
            {"description": " "},
            {"party": "X" * 161},
            {"category": "asset"},
            {"clock": "25:00"},
            {"day": str(self.today + timedelta(days=1))},
        ]:
            with self.subTest(changes=changes):
                self.assertEqual(self.save(draft, **changes).status_code, 400)
        Client.objects.filter(pk=self.team.pk).update(closed_through=self.today)
        self.assertIn("closed", self.save(draft).json()["error"])
        self.assertFalse(Bill.objects.exists())

    def test_questions_lookups_and_hypotheticals_do_not_propose_entries(self):
        for text in [
            "How much did I spend yesterday?",
            "Income this month",
            "Income for 2025",
            "Amount paid by Acorn in 2025",
            "Expenses 2024",
            "Paid in May 2024",
            "Overdue receivables",
            "What if I paid 500 for lunch?",
            "I did not spend 250",
            "invoice INV-101",
            "Paid INV-101",
            "Paid as of 2024-04-30",
            "I will spend ₹300 tomorrow",
            "How much did I earn in 2024",
            "Income by month",
        ]:
            with self.subTest(text=text):
                self.assertIsNone(entries.preview(text, self.team))
        self.assertFalse(Bill.objects.exists())

    def test_ambiguous_invalid_and_future_entries(self):
        for text in [
            "Spent -₹25 on lunch",
            "Paid 0 to Acorn",
            "Received $15",
            "Spent 15 euros",
            "Spent 100.009 on tea",
            "Spent 200 on lunch and 100 on dinner",
            "Spent 250 tomorrow",
            "Paid 500 for invoice INV-101",
            "I received 12,3 from Mira",
            "I spent 30 on 2025-02-31",
            "I spent 100 on 2099-10-30",
        ]:
            with self.subTest(text=text), self.assertRaises(entries.EntryError):
                entries.preview(text, self.team)
        self.assertFalse(Bill.objects.exists())

    @override_settings(OPENAI_CHAT_API_KEY="fixture")
    def test_spoken_amount_in_words_cannot_bypass_validation(self):
        details = entries.Details(
            category="expense",
            amount="500",
            currency="INR",
            description="tea",
            party="",
            day=None,
            clock="",
        )
        with patch.object(ai, "parse", return_value=details) as parse:
            draft = self.draft("I spent five hundred rupees on tea")
            self.assertEqual(draft["amount"], "500.00")
            self.assertEqual(parse.call_args.args[0], entries.Details)
            details.currency = "USD"
            with self.assertRaises(entries.EntryError):
                entries.preview("I spent five hundred rupees on tea", self.team)
        self.assertFalse(Bill.objects.exists())


@override_settings(OPENAI_CHAT_API_KEY="fixture")
class VoiceTests(LedgerCase):
    def setUp(self):
        self.client.force_login(self.user)

    def send(self, payload=None):
        if payload is None:
            from .base import audio_fixture

            payload = audio_fixture()
        return self.client.post("/chat/voice/", {"audio": SimpleUploadedFile("clip.webm", payload)})

    def test_transcription_returns_text_only_then_uses_normal_chat(self):
        text = "I spent 70 rupees on breakfast."

        def handler(request):
            self.assertTrue(request.url.path.endswith("/audio/transcriptions"))
            self.assertIn(settings.OPENAI_TRANSCRIPTION_MODEL.encode(), request.content)
            self.assertIn(b"message.wav", request.content)
            self.assertIn(b"audio/wav", request.content)
            return httpx.Response(200, json={"text": text})

        with httpx.Client(transport=httpx.MockTransport(handler)) as http:
            with patch.object(
                ai, "provider", return_value=OpenAI(api_key="fixture", http_client=http)
            ):
                self.assertEqual(self.send().json(), {"text": text})
        self.assertNotIn("thread", self.client.session)
        result = self.client.post("/chat/", {"question": text}).json()
        self.assertEqual(result["draft"]["amount"], "70.00")
        self.assertFalse(Bill.objects.exists())

    def test_upload_permissions_size_type_and_failure(self):
        with patch.object(ai, "provider") as provider:
            self.assertEqual(self.client.get("/chat/voice/").status_code, 405)
            self.assertEqual(self.send(b"%PDF-1.4").status_code, 400)
            with self.settings(MAX_FILE=5):
                self.assertEqual(self.send().status_code, 400)
            with self.settings(OPENAI_CHAT_API_KEY=""):
                self.assertEqual(self.send().status_code, 503)
            self.assertEqual(Browser().post("/chat/voice/").status_code, 403)
            protected = Browser(enforce_csrf_checks=True)
            protected.force_login(self.user)
            self.assertEqual(protected.post("/chat/voice/").status_code, 403)
            provider.assert_not_called()
            provider.return_value.audio.transcriptions.create.return_value.text = " "
            self.assertEqual(self.send().status_code, 400)
            provider.side_effect = RuntimeError("do not send to the client")
            response = self.send()
            self.assertEqual(response.status_code, 502)
            self.assertNotIn("do not send", response.json()["error"])
        self.assertFalse(Bill.objects.exists())
