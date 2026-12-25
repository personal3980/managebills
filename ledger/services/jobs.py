"""Bounded background reads. Raw files stay in memory, only checked fields reach MySQL."""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import BoundedSemaphore

from django.db import connections, transaction
from django.utils import timezone

from ledger.models import Client, ImportJob

from . import demo_budget, imports, vectors

workers = ThreadPoolExecutor(max_workers=2)
slots = BoundedSemaphore(8)
log = logging.getLogger(__name__)


def summary(job):
    return dict(
        id=job.pk,
        name=job.name,
        status=job.status,
        progress=job.progress,
        error=job.error,
        created=timezone.localtime(job.created).isoformat(timespec="minutes"),
    )


def start(client, file, background):
    data, digest = imports.read_file(file)
    if not slots.acquire(blocking=False):
        raise imports.ImportIssue("All import slots are busy. Please retry shortly.")
    queued = False
    try:
        job = ImportJob.objects.create(client=client, name=file.name, digest=digest)
        if background:
            workers.submit(worker, job, data)
            queued = True
            return summary(job)
        return process(job, data, review=False)
    finally:
        if not queued:
            slots.release()


def worker(job, data):
    try:
        process(job, data)
    except Exception:
        log.warning("Import job %s failed", job.pk)
    finally:
        connections.close_all()
        slots.release()


def process(job, data, review=True):
    def progress(n):
        if not ImportJob.objects.filter(pk=job.pk, status="processing").update(
            progress=n, updated=timezone.now()
        ):
            raise imports.ImportIssue("Import was interrupted.")

    try:
        payload = imports.prepare(job.client, job.name, data, job.digest, progress)
        if not job.client.available:
            raise imports.ImportIssue("Workspace expired.")
        job.status = "review"
        job.payload = payload
        job.progress = 100
        job.save(update_fields=["progress", "payload", "status", "updated"])
        # Older API clients may still post exact, deterministic mappings.
        if not review and not payload["ai_read"] and not payload["warnings"]:
            return finish(job.client, job.pk, {}, False)
        return summary(job)
    except Exception as e:
        error = (
            str(e)
            if isinstance(e, (imports.ImportIssue, demo_budget.BudgetError))
            else "Could not read this file. Check the format and AI configuration."
        )
        ImportJob.objects.filter(pk=job.pk).update(
            error=error, status="failed", payload={}, updated=timezone.now()
        )
        raise


def finish(client, pk, changes, cancel):
    with transaction.atomic():
        client = Client.objects.select_for_update().get(pk=client.pk)
        job = ImportJob.objects.select_for_update().get(pk=pk, client=client)
        if job.status != "review":
            raise imports.ImportIssue("This import is no longer awaiting review.")
        if not client.available or job.updated < timezone.now() - timedelta(days=1):
            raise imports.ImportIssue("Review expired. Please upload again.")
        if cancel:
            result = {}
            job.status = "cancelled"
        else:
            records = job.payload["records"]
            if not isinstance(changes, dict):
                raise imports.ImportIssue("Invalid changes.")
            for key, updates in changes.items():
                if (
                    not key.isdecimal()
                    or len(key) > 8
                    or int(key) >= len(records)
                    or not isinstance(updates, dict)
                    or set(updates)
                    - {
                        "party",
                        "kind",
                        "category",
                        "number",
                        "issued",
                        "due",
                        "total",
                        "paid",
                        "paid_on",
                    }
                ):
                    raise imports.ImportIssue("Invalid row or field.")
                records[int(key)].update(updates)
            result = imports.post(client, job.name, job.digest, job.payload)
            job.status = "posted"
        job.payload = result
        job.error = ""
        job.save(update_fields=["payload", "status", "updated"])
    if cancel:
        indexed = False
    elif result["strategy"] == "hierarchical":
        # The maintenance loop retries rows left pending after a worker interruption.
        transaction.on_commit(lambda: workers.submit(index_after_commit, client))
        indexed = False
    else:
        indexed = vectors.sync(client)
    return {**summary(job), **result, "indexed": indexed}


def index_after_commit(client):
    try:
        vectors.sync(client)
    finally:
        connections.close_all()


def expire():
    now = timezone.now()
    for status, limit, message in [
        ("processing", timedelta(hours=1), "Read interrupted. Please upload again."),
        ("review", timedelta(days=1), "Review expired. Please upload again."),
    ]:
        ImportJob.objects.filter(status=status, updated__lt=now - limit).update(
            status="failed", error=message, payload={}
        )
