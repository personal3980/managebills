"""Single-origin ASGI entrypoint. Django owns sessions, writes and admin."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from types import SimpleNamespace

from a2wsgi import WSGIMiddleware
from django.core.management import call_command
from django.core.wsgi import get_wsgi_application
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.staticfiles import StaticFiles

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django_app = get_wsgi_application()

from django.conf import settings
from django.contrib.auth import get_user
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.staticfiles import finders
from django.db import connections

from ledger.access import current_client
from ledger.services.books import SECTIONS, dashboard
from ledger.services.demo import purge_expired
from ledger.services.jobs import expire
from ledger.services.vectors import retry_pending


def run_maintenance(job):
    try:
        job()
    except Exception:
        logging.getLogger(__name__).exception("Maintenance %s failed. Will retry.", job.__name__)
    finally:
        connections.close_all()


async def schedule(job, seconds):
    while True:
        await asyncio.to_thread(run_maintenance, job)
        await asyncio.sleep(seconds)


def daily_backup():
    from django.utils import timezone

    folder = Path(settings.BACKUP_DIRECTORY)
    name = settings.DATABASES["default"]["NAME"]
    if not folder.is_absolute():
        raise ValueError("BACKUP_DIRECTORY must be absolute")
    if not any(folder.glob(f"{name}-{timezone.now():%Y%m%d}T*.sql")):
        call_command("backup_books", directory=folder)


@asynccontextmanager
async def lifespan(app):
    tasks = [
        asyncio.create_task(schedule(purge_expired, 10)),
        asyncio.create_task(schedule(retry_pending, 60)),
        asyncio.create_task(schedule(expire, 300)),
    ]
    if settings.BACKUP_DIRECTORY:
        tasks.append(asyncio.create_task(schedule(daily_backup, 3600)))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def limit_uploads(request, call_next):
    if request.method == "POST" and request.url.path in ("/upload/", "/chat/voice/"):
        length = request.headers.get("content-length", "")
        # Allow multipart framing. Django checks the exact file length.
        if not length.isdigit() or int(length) > settings.MAX_FILE + 65536:
            return Response(
                '{"error":"Choose one file up to 5 MB."}',
                status_code=413,
                media_type="application/json",
            )
    return await call_next(request)


@app.get("/api/ledger/")
def ledger(
    request: Request,
    response: Response,
    section: str = "overview",
    q: str = Query("", max_length=160),
    sort: str = "issued",
    desc: bool = True,
    page: int = Query(1, ge=1),
    months: int = Query(6, ge=1, le=12),
    status: str = "",
):
    try:
        if section not in SECTIONS:
            raise HTTPException(404)
        valid = {"party", "number", "kind", "issued", "due", "total", "balance", "disputed"}
        if section == "recurring":
            valid.update(["next", "projected"])
        if sort not in valid or status not in {"", "open", "paid", "overdue"}:
            raise HTTPException(422, "Unsupported sort or status for this section")
        key = request.cookies.get(settings.SESSION_COOKIE_NAME)
        session = SimpleNamespace(session=SessionStore(session_key=key))
        session.user = get_user(session)
        client = current_client(session)
        if not client:
            raise HTTPException(403, "Session expired or inactive")
        response.headers["Cache-Control"] = "private, no-store"
        return dashboard(client, section, q, sort, desc, page, months, status)
    finally:
        connections.close_all()


app.mount("/static/admin", StaticFiles(directory=finders.find("admin")))
app.mount("/static", StaticFiles(directory=settings.BASE_DIR / "static"))
app.mount("/", WSGIMiddleware(django_app))
