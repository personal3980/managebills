"""Only embeddings and opaque row IDs leave the SQL store for Chroma."""

import hashlib
import logging
import re
import threading
from functools import lru_cache

from django.conf import settings

from ledger.models import Bill, Client, Passage

from . import ai, demo_budget

log = logging.getLogger(__name__)
lock = threading.RLock()


@lru_cache
def database(path):
    import chromadb
    from chromadb.config import Settings

    return chromadb.PersistentClient(path=path, settings=Settings(anonymized_telemetry=False))


def model():
    return settings.OPENAI_EMBEDDING_MODEL if settings.OPENAI_CHAT_API_KEY else "local-words-v1"


def embed(texts, *, client):
    if settings.OPENAI_CHAT_API_KEY:

        def send():
            return ai.provider(client).embeddings.create(input=texts, model=model())

        if client.demo_until:
            demo_budget.require(client, model(), "text-embedding-3-small")
            # Reserve the model's per-input token limit, then charge reported usage.
            response = demo_budget.request(
                client, len(texts) * 8192 * 20, send, lambda usage: usage.total_tokens * 20
            )
        else:
            response = send()
        return [v.embedding for v in sorted(response.data, key=lambda v: v.index)]
    vectors = []
    for text in texts:
        v = [0.0] * 512
        for word in re.findall(r"\w+", text.lower()):
            v[int(hashlib.sha256(word.encode()).hexdigest(), 16) % len(v)] += 1
        vectors.append(v)
    return vectors


def collection(client):
    key = hashlib.sha256(model().encode()).hexdigest()[:12]
    return database(settings.CHROMA_PATH).get_or_create_collection(
        f"client-{client.namespace}-{key}",
        embedding_function=None,
        metadata={"hnsw:space": "cosine"},
    )


def describe(bill):
    return (
        f"{bill.number} {bill.party.name} {bill.kind} {bill.category} {bill.description} "
        f"issued {bill.issued} due {bill.due} {bill.total} recurring {bill.recurring}"
    )


def sync(client):
    try:
        bills = Bill.objects.filter(party__client=client, document__client=client).select_related(
            "party"
        )
        passages = Passage.objects.filter(document__client=client)
        for rows, prefix, to_text in [(bills, "b", describe), (passages, "p", lambda p: p.text)]:
            while batch := list(rows.exclude(indexed=model()).order_by("pk")[:64]):
                values = embed([to_text(row) for row in batch], client=client)
                with lock:
                    fresh = Client.objects.filter(pk=client.pk).first()
                    if not fresh or not fresh.available:
                        return False
                    collection(client).upsert(
                        ids=[f"{prefix}{row.pk}" for row in batch], embeddings=values
                    )
                    rows.filter(pk__in=[r.pk for r in batch]).update(indexed=model())
        return True
    except demo_budget.BudgetError:
        # Indexing is optional. The customer's committed entries remain available.
        return False
    except Exception as exc:
        log.warning("Indexing pending for client %s (%s)", client.pk, type(exc).__name__)
        return False


def search(client, question):
    try:
        query = embed([question], client=client)
        with lock:
            fresh = Client.objects.filter(pk=client.pk).first()
            if not fresh or not fresh.available:
                return []
            c = collection(client)
            if not c.count():
                return []
            return c.query(
                query_embeddings=query, n_results=min(20, c.count()), include=["distances"]
            )["ids"][0]
    except demo_budget.BudgetError:
        raise
    except Exception as exc:
        log.warning("Vector search unavailable (%s)", type(exc).__name__)
        return []


def retry_pending():
    """Retry unindexed rows after transient network or Chroma failures."""
    pending_bills = Bill.objects.filter(indexed="").values("party__client_id")
    pending_text = Passage.objects.filter(indexed="").values("document__client_id")
    for client in Client.objects.filter(active=True, pk__in=pending_bills.union(pending_text)):
        if client.available:
            sync(client)


def drop(client):
    db = database(settings.CHROMA_PATH)
    for item in db.list_collections():
        if item.name.startswith(f"client-{client.namespace}-"):
            db.delete_collection(item.name)
