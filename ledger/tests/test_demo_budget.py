import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from django.test import Client as Browser
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from openai import OpenAI

from ledger.models import Client, DemoBudget, ImportJob
from ledger.services import ai, assistant, demo, demo_budget, jobs, vectors, voice

MODELS = dict(
    OPENAI_CHAT_API_KEY="fixture",
    OPENAI_CHAT_MODEL="gpt-6-luna",
    OPENAI_EMBEDDING_MODEL="text-embedding-3-small",
    OPENAI_TRANSCRIPTION_MODEL="gpt-4o-mini-transcribe",
)


def recording():
    from .base import audio_fixture

    return SimpleUploadedFile("clip.wav", audio_fixture())


@override_settings(**MODELS)
class DemoBudgetTests(TestCase):
    def setUp(self):
        with patch.object(vectors, "sync"):
            self.client.post("/demo/")
        self.guest = Client.objects.get(pk=self.client.session["demo_id"])
        self.budget = self.guest.demo_budget

    def remaining(self, amount):
        self.budget.used_nusd = demo_budget.LIMIT - amount
        self.budget.save()

    def used(self):
        self.budget.refresh_from_db()
        return self.budget.used_nusd

    def test_exact_limit_blocks_all_paid_paths_and_keeps_books_accessible(self):
        self.assertEqual(demo_budget.LIMIT, 200_000_000)
        self.remaining(0)
        with patch.object(ai, "provider") as provider:
            for url, data in [
                ("/chat/", {"question": "How much is overdue?"}),
                ("/chat/", {"question": "I spent five hundred on lunch"}),
                ("/chat/voice/", {"audio": recording()}),
                ("/upload/", {"file": SimpleUploadedFile("note.txt", b"New vendor notes")}),
            ]:
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 429, response.content)
                self.assertEqual(response.json()["error"], demo_budget.REACHED)
                self.assertEqual(response.headers["X-Demo-AI-Notice"], demo_budget.REACHED)
            vectors.retry_pending()
            provider.assert_not_called()
        self.assertContains(self.client.get("/"), "$0.20 AI limit")
        self.assertEqual(self.client.get("/reports/2026/journal/csv/").status_code, 200)
        self.assertEqual(self.used(), demo_budget.LIMIT)

    def test_reentry_shares_the_budget_but_never_the_books(self):
        self.remaining(0)
        self.client.post("/logout/")
        with patch.object(ai, "provider") as provider:
            self.client.post("/demo/")
            provider.assert_not_called()
        current = Client.objects.get(pk=self.client.session["demo_id"])
        self.assertNotEqual(current.pk, self.guest.pk)
        self.assertEqual(current.demo_until, self.guest.demo_until)
        self.assertEqual(current.demo_budget_id, self.budget.pk)
        self.assertContains(self.client.get("/"), "$0.20 AI limit")
        other = Browser()
        with patch.object(vectors, "sync"):
            other.post("/demo/")
        self.assertNotContains(other.get("/"), "$0.20 AI limit")
        self.assertEqual(DemoBudget.objects.count(), 2)

    def test_simultaneous_first_visits_share_allowance_and_count_initial_embeddings(self):
        first, second = Browser(), Browser()
        login = first.get("/login/")
        cookie = login.cookies[demo_budget.COOKIE]
        self.assertTrue(cookie["httponly"])
        second.cookies[demo_budget.COOKIE] = cookie.value
        with patch.object(ai, "provider") as provider, patch.object(vectors, "collection"):
            embed = provider.return_value.embeddings.create
            embed.return_value = SimpleNamespace(data=[], usage=SimpleNamespace(total_tokens=100))
            first.post("/demo/")
            second.post("/demo/")
            self.assertEqual(embed.call_count, 2)
        clients = Client.objects.filter(
            pk__in=[first.session["demo_id"], second.session["demo_id"]]
        )
        self.assertEqual(clients.count(), 2)
        self.assertEqual(clients.values("demo_budget_id").distinct().count(), 1)
        self.assertEqual(clients.first().demo_budget.used_nusd, 2 * 100 * 20)

    def test_local_entry_can_still_be_saved_without_paying_for_indexing(self):
        self.remaining(0)
        with patch.object(ai, "provider") as provider:
            draft = self.client.post("/chat/", {"question": "Spent 250 on lunch"}).json()["draft"]
            result = self.client.post("/chat/", {"action": "save", "draft_id": draft["id"]})
            self.assertTrue(result.json()["saved"])
            self.assertFalse(result.json()["indexed"])
            self.assertEqual(result.headers["X-Demo-AI-Notice"], demo_budget.REACHED)
            provider.assert_not_called()

    def test_usage_reconciled_and_schema_counted_before_generation(self):
        requests = []

        def handler(request):
            data = json.loads(request.content)
            requests.append(data)
            if request.url.path.endswith("/input_tokens"):
                return httpx.Response(
                    200, json={"object": "response.input_tokens", "input_tokens": 80}
                )
            self.assertEqual(self.used(), demo_budget.chat_cost(80, 2048))
            self.assertEqual(data["max_output_tokens"], 2048)
            self.assertEqual(data["service_tier"], "default")
            self.assertEqual(data["prompt_cache_options"], {"mode": "explicit"})
            return httpx.Response(
                200,
                json={
                    "id": "resp_fixture",
                    "object": "response",
                    "created_at": 123,
                    "model": data["model"],
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "role": "assistant",
                            "status": "completed",
                            "id": "msg_fixture",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": '{"metric":"overdue"}',
                                    "annotations": [],
                                }
                            ],
                        }
                    ],
                    "usage": {"input_tokens": 80, "output_tokens": 23, "total_tokens": 103},
                },
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as transport:
            sdk = OpenAI(api_key="fixture", http_client=transport, max_retries=0)
            with patch.object(ai, "provider", return_value=sdk):
                result = ai.parse(assistant.Plan, "Plan", "overdue", client=self.guest)
        self.assertEqual(result.metric, "overdue")
        self.assertEqual(len(requests), 2)
        for key in ("text", "input", "model"):
            self.assertEqual(requests[0][key], requests[1][key])
        self.assertEqual(self.used(), 80 * 100 + 23 * 500)
        self.assertEqual(demo_budget.chat_cost(272001, 23), 272001 * 200 + 23 * 750)

    def test_voice_and_embedding_share_allowance_and_charge_reported_usage(self):
        with patch.object(ai, "provider") as provider:
            api = provider.return_value
            api.audio.transcriptions.create.return_value = SimpleNamespace(
                text="How much is overdue?",
                usage=SimpleNamespace(
                    type="tokens",
                    input_tokens=120,
                    output_tokens=6,
                    input_token_details=SimpleNamespace(text_tokens=20),
                ),
            )
            api.embeddings.create.return_value = SimpleNamespace(
                data=[], usage=SimpleNamespace(total_tokens=10)
            )
            voice.transcribe(recording(), client=self.guest)
            vectors.embed(["question"], client=self.guest)
        self.assertEqual(self.used(), 100 * 3000 + 20 * 1250 + 6 * 5000 + 10 * 20)

    def test_rejects_large_request_before_generation_and_unknown_models(self):
        self.remaining(demo_budget.chat_cost(10, 2048))
        with patch.object(ai, "provider") as provider:
            api = provider.return_value.responses
            api.input_tokens.count.return_value.input_tokens = 11
            with self.assertRaisesMessage(demo_budget.BudgetError, demo_budget.INSUFFICIENT):
                ai.parse(assistant.Plan, "Plan", "overdue", client=self.guest)
            api.parse.assert_not_called()
            self.assertEqual(self.used(), demo_budget.LIMIT - demo_budget.chat_cost(10, 2048))
            provider.reset_mock()
            with self.settings(OPENAI_CHAT_MODEL="unpriced"):
                with self.assertRaisesMessage(demo_budget.BudgetError, demo_budget.UNPRICED):
                    ai.parse(assistant.Plan, "Plan", "overdue", client=self.guest)
            provider.assert_not_called()

    def test_failure_and_missing_usage_keep_the_full_reservation(self):
        self.remaining(2 * 8192 * 20)
        with patch.object(ai, "provider") as provider:
            provider.return_value.embeddings.create.side_effect = [
                TimeoutError(),
                SimpleNamespace(data=[], usage=None),
            ]
            with self.assertRaises(TimeoutError):
                vectors.embed(["x"], client=self.guest)
            vectors.embed(["y"], client=self.guest)
            with self.assertRaisesMessage(demo_budget.BudgetError, demo_budget.REACHED):
                vectors.embed(["z"], client=self.guest)
            self.assertEqual(provider.return_value.embeddings.create.call_count, 2)
        self.assertEqual(self.used(), demo_budget.LIMIT)
        with ai.provider(self.guest) as api:
            self.assertEqual(api.max_retries, 0)

    def test_background_job_retains_clear_message(self):
        self.remaining(0)
        job = ImportJob.objects.create(client=self.guest, name="note.txt", digest="example")
        with patch.object(ai, "provider") as provider, self.assertRaises(demo_budget.BudgetError):
            jobs.process(job, b"Please collect next Friday")
        provider.assert_not_called()
        result = self.client.get(f"/imports/{job.pk}/").json()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], demo_budget.REACHED)

    def test_expiry_removes_allowance_and_blocks_stale_workers(self):
        past = timezone.now() - timedelta(seconds=1)
        DemoBudget.objects.update(expires_at=past)
        Client.objects.update(demo_until=past)
        with patch.object(vectors, "drop"):
            demo.purge_expired()
        self.assertFalse(DemoBudget.objects.exists())
        with self.assertRaises(demo_budget.BudgetError):
            vectors.embed(["old"], client=self.guest)


class ConcurrentBudgetTests(TransactionTestCase):
    def test_parallel_calls_cannot_spend_the_same_remaining_credit(self):
        guest = demo.create_demo()
        DemoBudget.objects.update(used_nusd=demo_budget.LIMIT - 1000)
        start = Barrier(4)
        send = Mock(return_value=SimpleNamespace(usage=None))

        def compete():
            try:
                start.wait(timeout=10)
                demo_budget.request(guest, 1000, send, lambda _: 1000)
                return True
            except demo_budget.BudgetError:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: compete(), range(4)))
        self.assertEqual(sum(results), 1)
        send.assert_called_once()
        self.assertEqual(DemoBudget.objects.get().used_nusd, demo_budget.LIMIT)
