import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from fastapi.testclient import TestClient

from config.asgi import app
from ledger.models import Bill, Client, Document, Passage
from ledger.services import assistant, demo, imports, vectors

from .base import LedgerCase


class IsolationTests(LedgerCase):
    @override_settings(SHOW_SAMPLE_FILES=False)
    def test_seed_is_idempotent_and_restricted_to_active_guests(self):
        guest = demo.create_demo()
        demo.seed(guest)
        self.assertEqual(Bill.objects.filter(document__client=guest).count(), 60)
        self.assertEqual(guest.document_set.count(), 1)
        guest.demo_until = timezone.now() - timedelta(seconds=1)
        guest.save()
        for client in (self.team, self.other, guest):
            with self.assertRaises(ValueError):
                demo.seed(client)
        self.client.force_login(self.user)
        self.assertFalse(Bill.objects.filter(document__client=self.team).exists())
        self.assertNotContains(self.client.get("/"), "Sample files")
        self.assertEqual(self.client.get("/samples/csv/").status_code, 404)

    def test_bill_pdf_and_write_require_ownership(self):
        bill = self.bill()
        stranger = get_user_model().objects.create_user("stranger")
        self.other.owner = stranger
        self.other.save()
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(f"/bills/{bill.pk}/pdf/").status_code, 404)
        self.assertEqual(
            self.client.post(
                f"/bills/{bill.pk}/update/", {"action": "pay", "amount": 4}
            ).status_code,
            404,
        )
        self.assertFalse(bill.settlements.exists())
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(f"/bills/{bill.pk}/pdf/").status_code, 200)

    def test_real_chroma_scoped_retrieval_and_expiration(self):
        with tempfile.TemporaryDirectory() as path, self.settings(CHROMA_PATH=path):
            self.other.demo_until = timezone.now() + timedelta(minutes=30)
            self.other.save()
            for client, code in [(self.team, "BLUE"), (self.other, "GREEN")]:
                note = SimpleUploadedFile("order.txt", f"Tracking code {code}".encode())
                self.assertTrue(imports.ingest(client, note)["indexed"])
            self.assertIn("BLUE", assistant.ask(self.team, "What is the tracking code?")["answer"])
            self.assertIn(
                "GREEN", assistant.ask(self.other, "What is the tracking code?")["answer"]
            )
            self.other.demo_until = timezone.now() - timedelta(seconds=1)
            self.other.save()
            demo.purge_expired()
            self.assertEqual(Passage.objects.count(), 1)
            self.assertEqual(vectors.database(path).count_collections(), 1)
            self.assertFalse(Client.objects.filter(pk=self.other.pk).exists())
            self.assertEqual(vectors.collection(self.team).count(), 1)
            vectors.drop(self.team)

    @patch("ledger.services.vectors.sync")
    def test_demo_access_closes_at_deadline(self, sync):
        self.client.post("/demo/")
        team = Client.objects.get(pk=self.client.session["demo_id"])
        self.assertAlmostEqual((team.demo_until - timezone.now()).total_seconds(), 1800, delta=5)
        self.assertEqual(self.client.post("/checkout/1/").status_code, 403)
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        team.demo_until = timezone.now() - timedelta(seconds=1)
        team.save()
        self.assertEqual(self.client.post("/chat/", {"question": "balance"}).status_code, 403)
        self.assertEqual(self.client.get("/reports/2025/balance/").status_code, 302)
        with patch.object(vectors, "drop") as drop:
            demo.purge_expired()
            drop.assert_called_once()
        self.assertFalse(Document.objects.filter(client=team).exists())
        self.assertFalse(Bill.objects.exists())

    def test_failed_embedding_can_be_retried(self):
        with tempfile.TemporaryDirectory() as path, self.settings(CHROMA_PATH=path):
            with patch.object(vectors, "embed", side_effect=RuntimeError):
                result = imports.ingest(
                    self.team,
                    SimpleUploadedFile("rows.csv", demo.sample(self.team, "csv").encode()),
                )
            self.assertFalse(result["indexed"])
            self.assertEqual(Bill.objects.filter(indexed="").count(), 3)
            vectors.retry_pending()
            self.assertEqual(vectors.collection(self.team).count(), 3)
            vectors.drop(self.team)


@override_settings(OPENAI_CHAT_API_KEY="")
class ApiTests(TransactionTestCase):
    def test_api_uses_authenticated_owner_and_rechecks_active(self):
        api = TestClient(app)
        self.assertEqual(api.get("/api/ledger/").status_code, 403)
        owner = get_user_model().objects.create_user("active")
        team = Client.objects.create(owner=owner, name="Active")
        other = demo.create_demo()
        self.client.force_login(owner)
        cookie = settings.SESSION_COOKIE_NAME
        api.cookies.set(cookie, self.client.cookies[cookie].value)
        self.assertEqual(api.get("/api/ledger/", params={"client": other.pk}).json()["total"], 0)
        document = Document.objects.create(client=team, name="Pagination fixture", digest="fixture")
        imports.store_records(document, demo.example_records(team))
        result = api.get("/api/ledger/", params={"sort": "total", "desc": False, "page": 2}).json()
        self.assertEqual(result["total"], 60)
        self.assertEqual(len(result["rows"]), 8)
        self.assertLessEqual(float(result["rows"][0]["total"]), float(result["rows"][-1]["total"]))
        self.assertEqual(api.get("/api/ledger/", params={"q": "not a party"}).json()["total"], 0)
        team.active = False
        team.save()
        self.assertEqual(api.get("/api/ledger/").status_code, 403)
        self.assertEqual(self.client.post("/chat/", {"question": "balance"}).status_code, 403)

    def test_asgi_upload_size_limit(self):
        api = TestClient(app)
        response = api.post("/upload/", content=b"x" * (settings.MAX_FILE + 65537))
        self.assertEqual(response.status_code, 413)


class CleanupTests(LedgerCase):
    def test_mysql_deletion_survives_chroma_outage(self):
        from ledger.models import RetiredIndex

        self.bill()
        self.team.demo_until = timezone.now() - timedelta(seconds=1)
        self.team.save()
        with patch.object(vectors, "drop", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                demo.purge_expired()
        self.assertFalse(Bill.objects.exists())
        self.assertFalse(Client.objects.filter(pk=self.team.pk).exists())
        self.assertTrue(RetiredIndex.objects.filter(namespace=self.team.namespace).exists())
        with patch.object(vectors, "drop"):
            demo.purge_expired()
        self.assertFalse(RetiredIndex.objects.exists())
