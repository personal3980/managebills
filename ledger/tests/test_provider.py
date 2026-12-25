"""Exercise the installed OpenAI SDK against in-memory HTTP responses."""

import json
from unittest.mock import patch

import httpx
from django.conf import settings
from django.test import TestCase, override_settings
from openai import OpenAI

from ledger.models import Client
from ledger.services import ai, assistant, imports, vectors


@override_settings(OPENAI_CHAT_API_KEY="fixture")
class ProviderTests(TestCase):
    def test_structured_output_and_embeddings(self):
        def handler(request):
            data = json.loads(request.content)
            if request.url.path.endswith("/input_tokens"):
                return httpx.Response(
                    200, json={"input_tokens": 128, "object": "response.input_tokens"}
                )
            if request.url.path.endswith("/embeddings"):
                self.assertEqual(data["model"], settings.OPENAI_EMBEDDING_MODEL)
                self.assertEqual(data["input"], ["a", "b"])
                return httpx.Response(
                    200,
                    json={
                        "object": "list",
                        "model": data["model"],
                        "data": [
                            {"object": "embedding", "index": i, "embedding": [float(i), 0.1]}
                            for i in (1, 0)
                        ],
                        "usage": {"prompt_tokens": 1, "total_tokens": 1},
                    },
                )
            self.assertEqual(data["model"], settings.OPENAI_CHAT_MODEL)
            self.assertFalse(data["store"])
            self.assertNotIn("tools", data)
            schema = data["text"]["format"]
            self.assertTrue(schema["strict"])
            self.assertNotIn('"default"', json.dumps(schema["schema"]))
            output = (
                {"metric": "overdue"}
                if schema["name"] == "Plan"
                else {"records": [], "incomplete": False}
            )
            return httpx.Response(
                200,
                json={
                    "id": "resp_fixture",
                    "object": "response",
                    "created_at": 1234,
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
                                    "text": json.dumps(output),
                                    "annotations": [],
                                }
                            ],
                        }
                    ],
                },
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as transport:
            sdk = OpenAI(api_key="fixture", http_client=transport)
            client = Client.objects.create(name="Fixture")
            with patch.object(ai, "provider", return_value=sdk):
                self.assertEqual(
                    ai.parse(assistant.Plan, "Plan", "overdue", client=client).metric, "overdue"
                )
                self.assertFalse(
                    ai.parse(imports.Extraction, "Extract", "note", client=client).incomplete
                )
                self.assertEqual(vectors.embed(["a", "b"], client=client), [[0.0, 0.1], [1.0, 0.1]])
