import logging
from datetime import date
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth import logout
from django.db import transaction
from django.db.models import Max, Min
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .access import current_client, workspace
from .models import Bill, Dispute, JournalEntry, Plan, Settlement
from .services import assistant, books, demo, imports, reports, samples, vectors

log = logging.getLogger(__name__)


@never_cache
def home(request):
    client = current_client(request)
    if not client:
        if request.user.is_staff:
            return redirect("/admin/")
        if request.user.is_authenticated:
            logout(request)
            return render(request, "registration/login.html", {"inactive": True}, status=403)
        return redirect("login")
    today = timezone.localdate()
    year = today.year - int(today.month < client.fiscal_month)
    dates = [today]
    for records, field in [
        (Bill.objects.filter(party__client=client, document__client=client), "issued"),
        (JournalEntry.objects.filter(client=client), "date"),
    ]:
        bounds = records.aggregate(first=Min(field), last=Max(field))
        dates.extend(d for d in bounds.values() if d)
    years = [d.year - int(d.month < client.fiscal_month) for d in dates]
    return render(
        request,
        "workspace.html",
        {
            "client": client,
            "samples": samples.FILES,
            "expires": int(client.demo_until.timestamp()) if client.demo_until else "",
            "years": range(max(years), min(year - 4, min(years)) - 1, -1),
            "current_year": year,
            "exports": reports.EXPORTS,
            "plans": Plan.objects.filter(active=True),
            "payments": client.payment_set.order_by("-created")[:10],
            "ai_enabled": bool(settings.OPENAI_CHAT_API_KEY),
            "today": today,
        },
    )


@require_POST
def start_demo(request):
    if request.user.is_authenticated:
        return redirect("home")
    if not current_client(request):
        client = demo.create_demo()
        request.session.flush()
        request.session["demo_id"] = client.pk
        request.session.set_expiry(client.demo_until)
        vectors.sync(client)
    return redirect("home")


@require_POST
@workspace
def upload(request, client):
    try:
        return JsonResponse(imports.ingest(client, request.FILES.get("file")))
    except imports.ImportIssue as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except Exception as exc:
        log.warning("Import failed (%s)", type(exc).__name__)
        return JsonResponse(
            {"error": "Import failed. Check the file and OpenAI configuration."}, status=502
        )


@require_POST
@workspace
def chat(request, client):
    question = request.POST.get("question", "").strip()
    if not 1 <= len(question) <= 600:
        return JsonResponse({"error": "Ask a question of up to 600 characters."}, status=400)
    try:
        return JsonResponse(assistant.ask(client, question, request.POST.get("previous", "")[:600]))
    except ValueError:
        return JsonResponse(
            {"error": "Check your question and use valid dates such as 2025-04-30."}, status=400
        )
    except Exception as exc:
        log.warning("Chat failed (%s)", type(exc).__name__)
        return JsonResponse(
            {"error": "Could not verify an answer. Check the dates and AI configuration."},
            status=502,
        )


def download(data, filename, mime="application/pdf"):
    response = HttpResponse(data, content_type=mime)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    return response


@workspace
def sample(request, client, kind):
    if kind == "csv":
        return download(demo.sample(client, kind), "bills.csv", "text/csv")
    if kind == "txt":
        return download("\n".join(demo.sample(client, kind)), "voucher.txt", "text/plain")
    if kind in ("pdf", "voucher"):
        filename = "invoice.pdf" if kind == "pdf" else "payment-voucher.pdf"
        return download(demo.sample(client, kind), filename)
    if kind == "xlsx":
        return download(
            demo.sample(client, kind),
            "bill-register.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    raise Http404


@workspace
def bill_pdf(request, client, pk):
    try:
        day = (
            date.fromisoformat(request.GET["as_of"])
            if "as_of" in request.GET
            else timezone.localdate()
        )
    except ValueError as exc:
        raise Http404 from exc
    bill = get_object_or_404(books.balance_rows(client, day), pk=pk)
    kind = "invoice" if bill.kind == "receivable" else "purchase-bill"
    reference = slugify(bill.number) or bill.pk
    return download(reports.bill_pdf(client, bill, day), f"{kind}-{reference}.pdf")


@workspace
def report(request, client, year, kind, csv=False):
    if kind not in reports.EXPORTS or not 1001 <= year <= 9997:
        raise Http404
    if csv:
        return download(
            reports.statement_csv(client, kind, year),
            f"{kind}-{year}.csv",
            "text/csv; charset=utf-8",
        )
    return download(reports.statement_pdf(client, kind, year), f"{kind}-{year}.pdf")


@require_POST
@workspace
@transaction.atomic
def update(request, client, pk):
    now = timezone.localtime()
    today = now.date()
    get_object_or_404(
        Bill.objects.select_for_update(), party__client=client, document__client=client, pk=pk
    )
    bill = books.balance_rows(client).get(pk=pk)
    action = request.POST.get("action")
    if action == "resolve":
        bill.disputes.filter(resolved__isnull=True).update(resolved=today)
    else:
        try:
            amount = Decimal(request.POST.get("amount", ""))
            valid = (
                amount.is_finite()
                and 0 < amount <= bill.balance - bill.disputed
                and amount.as_tuple().exponent >= -2
            )
        except InvalidOperation:
            valid = False
        if not valid or today < bill.issued:
            return JsonResponse(
                {
                    "error": "Enter a positive amount within the undisputed balance of an issued bill."
                },
                status=400,
            )
        if action == "pay":
            Settlement.objects.create(
                bill=bill, date=today, time=now.time().replace(microsecond=0), amount=amount
            )
        elif action == "dispute":
            Dispute.objects.create(
                bill=bill, opened=today, amount=amount, reason=request.POST.get("reason", "")[:240]
            )
        else:
            raise Http404
    return JsonResponse({"updated": True})
