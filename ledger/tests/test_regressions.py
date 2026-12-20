"""Regression cases from the release review. All amounts and accounts are synthetic."""

import uuid
from datetime import date, time, timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from dateutil.relativedelta import relativedelta
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.test import RequestFactory, override_settings
from django.utils import timezone
from openpyxl import Workbook
from pypdf import PdfReader, PdfWriter

from ledger.models import Bill, Client, ImportJob, JournalEntry, Party, Passage, Payment, Plan
from ledger.payments import reconcile, record_event
from ledger.services import assistant, books, demo, imports, invoices, jobs, questions, reports

from .base import LedgerCase


def csv_file(header="", data=""):
    return SimpleUploadedFile(
        "bill.csv",
        (
            "number,party,kind,issued,due,total,currency" + header + "\n"
            "ABC,Acorn,receivable,2024-04-01,2024-04-15,100,INR" + data
        ).encode(),
    )


class DocumentTests(LedgerCase):
    def setUp(self):
        self.client.force_login(self.user)
        self.sync = patch("ledger.services.vectors.sync", return_value=True).start()
        self.addCleanup(patch.stopall)

    def test_roles_are_relative_to_the_workspace(self):
        row = imports.Record(
            number="ORB-110",
            issuer="Orbit",
            buyer="North",
            party="North",
            kind="receivable",
            category="sales",
            issued="2025-04-01",
            due="2025-04-30",
            total=250,
            paid=50,
            paid_on="2025-04-02",
            currency="INR",
        )
        chunk = imports.Chunk([], text="SALES INVOICE Bill to North", ai_read=True)
        imports.check_roles(row, self.team, chunk)
        self.assertEqual((row.kind, row.party, row.category), ("payable", "Orbit", "expense"))
        self.assertTrue(chunk.warnings)
        imports.store_records(self.doc, [row])
        self.assertEqual(books.balance_rows(self.team).get().balance, 200)
        self.assertEqual(reports.statements(self.team, 2025)[2]["entries"][1].debit, "payables")
        self.other.name = "Orbit"
        imports.check_roles(row, self.other, chunk)
        self.assertEqual((row.kind, row.party, row.category), ("receivable", "North", "sales"))

    def test_reject_mixed_pdf_and_repeated_text(self):
        out = BytesIO()
        pdf = PdfWriter()
        pdf.append(BytesIO(demo.sample(self.team, "pdf")))
        pdf.add_blank_page(500, 600)
        pdf.write(out)
        for name, data in [
            ("multi.pdf", out.getvalue()),
            ("two.txt", b"number: A\ntotal: 10\nnumber: B\ntotal: 20"),
        ]:
            with self.assertRaisesRegex(imports.ImportIssue, "separately"):
                imports.ingest(self.team, SimpleUploadedFile(name, data))
        self.assertFalse(Bill.objects.exists())

    def test_payment_alias_unknown_header_and_missing_amount(self):
        for extra, value in [(",remitted", ",80"), (",paid_on", ",2024-04-02")]:
            with self.assertRaises(imports.ImportIssue):
                imports.ingest(self.team, csv_file(extra, value))
        imports.ingest(self.team, csv_file(",payment,paid_on", ",80,2024-04-02"))
        self.assertEqual(books.balance_rows(self.team).get().balance, 20)

    def test_clocks_and_offsets(self):
        args = dict(
            number="XX",
            party="Party",
            kind="payable",
            issued="2024-04-01",
            due="2024-04-09",
            currency="INR",
            total=100,
        )
        row = imports.Record(**args, issued_time="11:23:00")
        self.assertEqual(row.issued_time, time(11, 23))
        with timezone.override("Asia/Kolkata"):
            for extra in [dict(issued_time="23:00:00Z"), dict(issued="2024-04-01T23:00:00+00:00")]:
                row = imports.Record(**(args | extra))
                self.assertEqual((row.issued, row.issued_time), (date(2024, 4, 2), time(4, 30)))
        for extra in [
            dict(issued_time="17:00", paid=50, paid_on="2024-04-01", paid_time="06:00"),
            dict(issued="2024-04-01T17:00", issued_time="06:00"),
        ]:
            with self.assertRaises(ValueError):
                imports.Record(**(args | extra))

    def test_uncached_formula_identifies_cell(self):
        workbook = Workbook()
        workbook.active.title = "Bills"
        workbook.active.append(["total"])
        workbook.active.append(["=100+50"])
        out = BytesIO()
        workbook.save(out)
        with self.assertRaisesRegex(imports.ImportIssue, "Bills, row 2, cell A2"):
            imports.ingest(self.team, SimpleUploadedFile("test.xlsx", out.getvalue()))

    def test_review_is_scoped_atomic_and_idempotent(self):
        data, digest = imports.read_file(csv_file())
        job = ImportJob.objects.create(client=self.team, name="x.csv", digest=digest)
        jobs.process(job, data)
        self.assertFalse(Bill.objects.exists())
        url = f"/imports/{job.pk}/"
        self.assertEqual(self.client.post(url).status_code, 400)
        self.assertEqual(self.client.get(url).json()["records"][0]["number"], "ABC")
        with self.assertRaises(ImportJob.DoesNotExist):
            jobs.finish(self.other, job.pk, {}, False)
        self.assertEqual(
            self.client.post(
                url, {"confirm": "yes", "changes": '{"0":{"party":"Oak"}}'}
            ).status_code,
            200,
        )
        self.assertEqual(self.client.post(url, {"confirm": "yes"}).status_code, 400)
        self.assertEqual(Bill.objects.get().party.name, "Oak")
        self.sync.assert_called_once()

    def test_import_cancellation_and_expiry(self):
        for cancel in (True, False):
            data, digest = imports.read_file(csv_file())
            job = ImportJob.objects.create(client=self.team, name="x.csv", digest=digest)
            jobs.process(job, data)
            if cancel:
                jobs.finish(self.team, job.pk, {}, True)
            else:
                ImportJob.objects.filter(pk=job.pk).update(
                    updated=timezone.now() - timedelta(days=2)
                )
                jobs.expire()
            job.refresh_from_db()
            self.assertEqual(job.status, "cancelled" if cancel else "failed")
            self.assertFalse(job.payload)
        self.assertFalse(Bill.objects.exists())

    def test_ai_upload_requires_confirmation_without_browser_flag(self):
        with (
            override_settings(OPENAI_CHAT_API_KEY="mock"),
            patch.object(
                imports.ai,
                "parse",
                side_effect=[
                    imports.Extraction(
                        records=[
                            imports.Record(
                                number="X",
                                party="Orbit",
                                issuer="Orbit",
                                buyer="North",
                                kind="receivable",
                                currency="INR",
                                issued="2025-03-01",
                                due="2025-03-02",
                                total=150,
                            )
                        ],
                        incomplete=False,
                    ),
                    imports.Review(complete_and_accurate=True),
                ],
            ),
        ):
            response = self.client.post(
                "/upload/",
                {"file": SimpleUploadedFile("source.txt", b"Orbit SALES INVOICE - Bill to North")},
            )
        self.assertEqual(response.status_code, 202)
        job = ImportJob.objects.get()
        self.assertEqual(job.payload["confidence"], "low")
        self.assertEqual(job.payload["records"][0]["kind"], "payable")
        self.assertFalse(Bill.objects.exists())

    def test_failed_history_error_download(self):
        self.assertEqual(
            self.client.post("/upload/", {"file": csv_file(",typo", ",10")}).status_code, 400
        )
        job = self.client.get("/imports/").json()["jobs"][0]
        self.assertEqual(job["status"], "failed")
        self.assertContains(self.client.get(f"/imports/{job['id']}/?errors=1"), "typo")

    def test_samples_reconstruct_quantity_rate_and_reference(self):
        for kind, count, ref, title in [
            ("pdf", 3, "BW-7421", "INVOICE"),
            ("voucher", 2, "BK-074129", "PAYMENT VOUCHER"),
        ]:
            imports.ingest(
                self.team, SimpleUploadedFile("sample.pdf", demo.sample(self.team, kind))
            )
            bill = books.balance_rows(self.team).get(reference=ref)
            self.assertEqual(bill.lines.count(), count)
            text = (
                PdfReader(BytesIO(reports.bill_pdf(self.team, bill, timezone.localdate())))
                .pages[0]
                .extract_text()
            )
            for term in [title, ref, "UNIT PRICE", "Reconstructed", bill.lines.last().description]:
                self.assertIn(term, text)

    def test_line_reconciliation(self):
        args = dict(
            number="XX",
            party="Party",
            kind="payable",
            issued="2024-04-01",
            due="2024-04-09",
            currency="INR",
            total=100,
            items=[dict(description="Paper", quantity="2", rate="50", amount="100")],
            tax=10,
        )
        with self.assertRaises(ValueError):
            imports.Record(**args)
        imports.store_records(self.doc, [imports.Record(**args, discount=10)])
        self.assertEqual(Bill.objects.get().tax, 10)

    def test_unicode_and_large_amounts(self):
        self.party.name = "München 株式会社 東京"
        self.party.save()
        self.bill("AC/100")
        self.bill("AC100")
        files = [self.client.get(f"/bills/{bill.pk}/pdf/") for bill in Bill.objects.all()]
        self.assertNotEqual(files[0]["Content-Disposition"], files[1]["Content-Disposition"])
        for raw in [
            files[0].content,
            *[reports.statement_pdf(self.team, k, 2024) for k in reports.EXPORTS],
        ]:
            text = " ".join(page.extract_text() for page in PdfReader(BytesIO(raw)).pages)
            self.assertIn("株式会社", text)
        for code in ("AED", "JPY", "CHF", "INR"):
            self.assertIn("only", invoices.amount_words(Decimal("99999999999999.99"), code))


class AnswerTests(LedgerCase):
    def setUp(self):
        self.search = patch("ledger.services.assistant.vectors.search", return_value=[]).start()
        self.addCleanup(patch.stopall)

    def answer(self, q):
        return assistant.ask(self.team, q)["answer"]

    def test_exact_party_ambiguity_and_unknown_identifiers(self):
        self.bill("abc", total=110)
        self.bill(
            "XYZ", total=310, party=Party.objects.create(client=self.team, name="Acorn Retail")
        )
        self.assertIn("110.00", self.answer("What is the outstanding amount just for Acorn?"))
        self.assertIn("310.00", self.answer("Acorn Retail balance"))
        self.assertIn("110.00", self.answer("Balance on invoice abc?"))
        self.assertIn("Choose", self.answer("Balance for Acor"))
        for query in (
            "Balance for Missing Industries",
            "Balance on invoice 123456",
            "Balance for Acorn USA",
        ):
            self.assertFalse(assistant.ask(self.team, query)["evidence"])
        with (
            override_settings(OPENAI_CHAT_API_KEY="mock"),
            patch.object(
                assistant.ai, "parse", return_value=assistant.Plan(metric="balance", party="Acorn")
            ),
        ):
            self.assertIn("110.00", self.answer("Acorn balance"))
            self.assertIn("310.00", self.answer("Acorn Retail balance"))

    def test_activity_snapshot_and_statistics(self):
        bill = self.bill(total=55)
        bill.settlements.create(date=date(2024, 4, 10), amount=20)
        bill.settlements.create(date=date(2024, 4, 11), amount=35)
        for q, result in [
            ("What was paid on 2024-04-11?", "35.00"),
            ("paid as of 2024-04-11", "55.00"),
            ("Maximum payment", "35.00"),
            ("average paid", "27.50"),
            ("average paid by month", "27.50"),
            ("payments in 2023", "0.00"),
            ("balance of INV-101", "0.00"),
        ]:
            self.assertIn(result, self.answer(q), q)
        self.assertEqual(len(assistant.ask(self.team, "balance of INV-101")["evidence"]), 1)
        self.bill("half").settlements.create(date=date(2024, 5, 10), amount=20)
        self.assertIn("1 bill", self.answer("How many bills were paid in full?"))

    def test_dispute_period_and_snapshot(self):
        self.bill().disputes.create(opened=date(2024, 5, 28), resolved=date(2024, 6, 1), amount=30)
        for q, result in [
            ("Disputes in May 2024", "30.00"),
            ("Disputes in April 2024", "0.00"),
            ("Disputes resolved in June 2024", "30.00"),
            ("Disputes as of 2024-06-02", "0.00"),
        ]:
            self.assertIn(result, self.answer(q), q)

    def test_relative_and_fiscal_periods_and_statements(self):
        self.bill(total=110)
        self.team.fiscal_month = 7
        self.assertIn("2024-07-01", self.answer("Gross profit FY 2024-25"))
        self.assertIn("110.00", self.answer("Gross profit in April 2024"))
        self.assertIn("Total assets", self.answer("Balance sheet as of 2024-04-30"))
        self.assertIn("Net profit", self.answer("P/L in 2024"))
        self.assertIn(
            "last month", questions.followup("And last month?", "Gross profit this month?")
        )
        next_month = timezone.localdate().replace(day=1) + relativedelta(months=1)
        self.bill("NEXT", total=99, due=next_month)
        self.assertIn("99.00", self.answer("Due next month"))
        self.assertNotIn("209.00", self.answer("Due next month"))

    def test_notes_need_specific_terms(self):
        deposit = Passage.objects.create(document=self.doc, text="Deposit code ORANGE")
        dispatch = Passage.objects.create(document=self.doc, text="Dispatch code MINT-541")
        self.search.return_value = [f"p{p.pk}" for p in (deposit, dispatch)]
        self.assertIn("MINT-541", self.answer("What is the dispatch code?"))
        self.assertNotIn("ORANGE", self.answer("What is the moon code?"))

    def test_payable_schedule_projection(self):
        today = timezone.localdate()
        self.bill("sale", total=250, due=today, recurring="weekly")
        b = self.bill(
            "rent", total=110, kind="payable", category="expense", due=today, recurring="weekly"
        )
        b.settlements.create(date=today, amount=50)
        self.assertIn("60.00", self.answer("Upcoming recurring payments"))
        self.assertIn(
            "280.00",
            self.answer(f"Recurring payments from {today} to {today + timedelta(days=14)}"),
        )
        self.assertEqual(books.balance_rows(self.team).get(pk=b.pk).balance, 60)


class PostingTests(LedgerCase):
    def setUp(self):
        self.client.force_login(self.user)

    def test_duplicate_and_distinct_payments_reversal_and_void(self):
        bill = self.bill()
        url = f"/bills/{bill.pk}/update/"
        data = dict(action="pay", amount="4.12", request_id=str(uuid.uuid4()))
        for _ in range(2):
            self.assertEqual(self.client.post(url, data).status_code, 200)
        self.assertEqual(self.client.post(url, data | {"amount": "5"}).status_code, 400)
        self.client.post(url, data | {"request_id": str(uuid.uuid4())})
        self.assertEqual(bill.settlements.count(), 2)
        for row in bill.settlements.all():
            self.assertEqual(
                self.client.post(
                    url, dict(action="reverse", target=row.pk, reason="Correction")
                ).status_code,
                200,
            )
        self.assertEqual(books.balance_rows(self.team).get().paid, 0)
        self.client.post(url, dict(action="void", reason="Wrong customer"))
        self.assertFalse(books.balance_rows(self.team).exists())
        self.assertTrue(books.balance_rows(self.team, date(2024, 4, 3)).exists())
        self.assertEqual(bill.operations.count(), 5)
        self.assertEqual(
            dict(
                reports.for_period(self.team, date(2024, 4, 1), timezone.localdate())[2]["balance"]
            )["Total assets"],
            0,
        )

    def test_selective_dispute_resolution(self):
        b = self.bill()
        cases = [
            b.disputes.create(amount=20, opened=timezone.localdate(), reason="Damaged")
            for _ in range(2)
        ]
        url = f"/bills/{b.pk}/update/"
        self.assertContains(self.client.get(f"/bills/{b.pk}/"), "Damaged")
        for payload in [{}, {"target": "all"}, {"target": 9999}]:
            self.assertEqual(
                self.client.post(url, {"action": "resolve", **payload}).status_code, 400
            )
        self.client.post(url, dict(action="resolve", target=cases[0].pk))
        self.assertEqual(books.balance_rows(self.team).get().disputed, 20)
        detail = self.client.get(f"/bills/{b.pk}/").json()
        self.assertEqual(detail["bill"]["disputed"], "20.00")
        self.assertEqual(len([row for row in detail["disputes"] if not row["resolved"]]), 1)

    def test_journal_currency_lock_closed_books_and_demo_selector(self):
        c = self.other
        j = JournalEntry.objects.create(
            client=c,
            date=date(2024, 4, 2),
            amount=50,
            debit="cash",
            credit="capital",
            memo="Opening",
        )
        c.currency = "USD"
        with self.assertRaises(ValidationError):
            c.save()
        self.team.closed_through = date(2025, 3, 31)
        self.team.save()
        j.client = self.team
        with self.assertRaises(ValidationError):
            j.full_clean()
        with self.assertRaisesRegex(imports.ImportIssue, "closed"):
            imports.ingest(self.team, csv_file())
        temp = Client.objects.create(
            name="Temporary", demo_until=timezone.now() + timedelta(minutes=5)
        )
        field = admin.site._registry[JournalEntry].formfield_for_foreignkey(
            JournalEntry._meta.get_field("client"), RequestFactory().get("/")
        )
        self.assertNotIn(temp, field.queryset)

    def test_future_cutoff_precision_and_chart(self):
        today = timezone.localdate()
        future = self.bill(
            "future", issued=today + timedelta(days=1), due=today + timedelta(days=7)
        )
        self.bill("large", total="99999999999999.99", issued=today, due=today)
        b = self.bill("small", total=560, issued=today, due=today)
        b.disputes.create(amount=50, opened=today)
        self.assertEqual(self.client.get(f"/bills/{future.pk}/pdf/").status_code, 404)
        result = books.dashboard(self.team, "disputes", "small", "issued", True, 1, 6, "open")
        self.assertEqual(result["metrics"][0]["value"], "100000000000559.99")
        self.assertEqual(result["chart"][str(today)[:7]]["receivable"], "50.00")
        self.assertEqual(books.balance_rows(self.team).count(), 2)
        self.assertEqual(books.balance_rows(self.team, future=True).count(), 1)

    def test_login_clears_demo_expiry(self):
        self.client.logout()
        session = self.client.session
        session["demo_id"] = self.other.pk
        session.set_expiry(500)
        session.save()
        self.client.force_login(self.user)
        self.assertNotIn("demo_id", self.client.session)
        self.assertGreater(self.client.session.get_expiry_age(), 500)

    def test_reindex_unknown(self):
        with self.assertRaises(CommandError):
            call_command("reindex", client=999999)

    def test_delayed_older_payment_cannot_downgrade_and_failure_persists(self):
        def pay(name):
            plan = Plan.objects.create(name=name, price=50)
            return Payment.objects.create(
                plan=plan, client=self.team, amount=50, stripe_id="cs_" + name
            )

        older, newer = pay("Starter"), pay("Pilot")

        def event(payment, kind):
            obj = dict(
                id=payment.stripe_id,
                payment_status="paid",
                metadata={"payment": str(payment.pk)},
                amount_total=5000,
                currency="inr",
            )
            record_event(dict(type=kind, id=kind + payment.stripe_id, data=dict(object=obj)))

        event(newer, "checkout.session.completed")
        event(older, "checkout.session.async_payment_succeeded")
        self.team.refresh_from_db()
        self.assertEqual(self.team.plan_id, newer.plan_id)
        pending = pay("Other")
        event(pending, "payment_intent.payment_failed")
        event(pending, "checkout.session.expired")
        pending.refresh_from_db()
        self.assertEqual(pending.status, "failed")
        self.assertEqual(pending.paymentevent_set.count(), 2)
        with patch(
            "ledger.payments.stripe.checkout.Session.retrieve",
            return_value=dict(
                id=pending.stripe_id,
                metadata={"payment": str(pending.pk)},
                payment_status="paid",
                amount_total=5000,
                currency="inr",
            ),
        ):
            reconcile(pending)
        self.team.refresh_from_db()
        self.assertEqual(self.team.plan_id, pending.plan_id)
