import io
from datetime import date
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from openpyxl import Workbook
from PIL import Image

from ledger.models import Bill, Document, Passage
from ledger.services import books, demo, imports, reports

from .base import LedgerCase


def upload(name, data):
    return SimpleUploadedFile(name, data.encode() if isinstance(data, str) else data)


@patch("ledger.services.vectors.sync", return_value=True)
class ImportTests(LedgerCase):
    @override_settings(SHOW_SAMPLE_FILES=True)
    def test_all_sample_downloads(self, sync):
        self.client.force_login(self.user)
        for ext, count in [("csv", 3), ("txt", 1), ("pdf", 1)]:
            sample = self.client.get(f"/samples/{ext}/")
            response = self.client.post(
                "/upload/", {"file": upload(f"sample.{ext}", sample.content)}
            )
            self.assertEqual(response.json()["bills"], count)
        self.assertEqual(Bill.objects.count(), 5)
        self.assertEqual(sync.call_count, 3)

    def test_limit_precedes_read(self, sync):
        too_big = MagicMock(size=settings.MAX_FILE + 1)
        with self.assertRaises(imports.ImportIssue):
            imports.ingest(self.team, too_big)
        too_big.read.assert_not_called()
        self.assertFalse(sync.called)

    def test_reject_corrupt_or_unknown_formats(self, sync):
        for name in ("bad.xlsx", "bad.docx", "bad.png", "bad.pdf", "bad.exe"):
            with self.assertRaises(imports.ImportIssue):
                imports.ingest(self.team, upload(name, b"broken"))
        self.assertFalse(sync.called)

    def test_deduplicate_per_workspace_and_rollback_entire_file(self, sync):
        data = demo.sample(self.team, "csv")
        for client in [self.team, self.other]:
            imports.ingest(client, upload("a.csv", data))
        with self.assertRaises(imports.ImportIssue):
            imports.ingest(self.team, upload("copy.csv", data))
        with self.assertRaises(imports.ImportIssue):
            imports.ingest(self.team, upload("duplicate.csv", data.replace("SI-8401", "SI-8404")))
        self.assertEqual(Bill.objects.count(), 6)
        self.assertFalse(Bill.objects.filter(number="SI-8404").exists())

    def test_validation_before_writes(self, sync):
        text = "\n".join(demo.sample(self.team, "txt"))
        for invalid in (
            text.replace("INR", "USD"),
            text.replace("1460.00", "-1"),
            text + "\npaid: 1500\npaid_on: 2024-04-01",
            text + "\ndisputed: 25",
        ):
            with self.assertRaises(imports.ImportIssue):
                imports.ingest(self.team, upload("voucher.txt", invalid))
        self.assertFalse(Bill.objects.exists())
        self.assertFalse(sync.called)

    def test_excel_and_supervisor(self, sync):
        book = Workbook()
        ws = book.active
        ws.append(
            ["number", "party", "kind", "issued", "due", "total", "currency", "paid", "paid_on"]
        )
        for i in range(61):
            ws.append(
                [
                    i + 1,
                    "Oak",
                    "receivable",
                    date(2024, 4, 1),
                    date(2024, 4, 2),
                    25.5,
                    "INR",
                    10,
                    date(2024, 4, 1),
                ]
            )
        out = io.BytesIO()
        book.save(out)
        result = imports.ingest(self.team, upload("bills.xlsx", out.getvalue()))
        self.assertEqual(result["strategy"], "hierarchical")
        self.assertEqual(result["bills"], 61)
        self.assertEqual(Bill.objects.get(number="1").settlements.get().amount, 10)

    def test_word_passage(self, sync):
        data = io.BytesIO()
        with ZipFile(data, "w") as doc:
            doc.writestr(
                "word/document.xml",
                '<doc xmlns:w="word"><w:p><w:t>Terms: net 25 days</w:t></w:p></doc>',
            )
        result = imports.ingest(self.team, upload("note.docx", data.getvalue()))
        self.assertEqual(result["notes"], 1)
        self.assertEqual(Passage.objects.get().text, "Terms: net 25 days")

    @override_settings(OPENAI_CHAT_API_KEY="fixture")
    def test_image_retry_after_rejected_extraction(self, sync):
        buf = io.BytesIO()
        Image.new("RGB", (10, 10)).save(buf, format="PNG")
        bill = imports.Record(
            number="DOC-1",
            party="Northwind",
            issued="2024-01-15",
            due="2024-01-30",
            total="155.44",
            currency="INR",
            kind="receivable",
        )
        candidate = imports.Extraction(records=[bill], incomplete=False)
        reviews = [
            candidate,
            imports.Review(complete_and_accurate=False),
            candidate,
            imports.Review(complete_and_accurate=True),
        ]
        with patch.object(imports.ai, "parse", side_effect=reviews) as parse:
            imports.ingest(self.team, upload("scan.png", buf.getvalue()))
        self.assertEqual(parse.call_count, 4)
        self.assertEqual(parse.call_args_list[0].args[2][0]["type"], "input_image")
        self.assertEqual(Bill.objects.get().number, "DOC-1")

    @override_settings(OPENAI_CHAT_API_KEY="fixture")
    def test_unverified_pdf_never_commits(self, sync):
        self.bill()
        day = date(2024, 4, 5)
        data = reports.bill_pdf(self.team, books.balance_rows(self.team, day).get(), day)
        with patch.object(
            imports.ai, "parse", return_value=imports.Extraction(records=[], incomplete=True)
        ) as parse:
            with self.assertRaises(imports.ImportIssue):
                imports.ingest(self.team, upload("bill.pdf", data))
        self.assertTrue(
            parse.call_args.args[2][0]["file_data"].startswith("data:application/pdf;base64,")
        )
        self.assertEqual(parse.call_count, 2)
        self.assertEqual(Document.objects.count(), 1)
