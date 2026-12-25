import json
import logging
import uuid
from datetime import date

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView
from django.core.exceptions import ValidationError
from django.db.models import Max, Min
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import razorpay
from .access import current_client, workspace
from .captcha import CaptchaForm
from .models import Bill, Client, ImportJob, JournalEntry, Operation, Payment
from .payments import offered_plans
from .services import (
    actions,
    assistant,
    books,
    demo,
    demo_budget,
    entries,
    imports,
    jobs,
    questions,
    reports,
    samples,
    vectors,
    voice,
)

log = logging.getLogger(__name__)


def budget_cookie(request):
    return request.get_signed_cookie(demo_budget.COOKIE, default=None, max_age=demo_budget.WINDOW)


def set_budget_cookie(response, key, **lifetime):
    response.set_signed_cookie(
        demo_budget.COOKIE,
        str(key),
        httponly=True,
        samesite="Lax",
        secure=settings.SESSION_COOKIE_SECURE,
        **lifetime,
    )


class CustomerLogin(CaptchaForm, AuthenticationForm):
    captcha_action = "signin"


class SignInView(LoginView):
    authentication_form = CustomerLogin

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        # Concurrent first clicks from the same login page share one allowance.
        if not budget_cookie(request):
            set_budget_cookie(response, uuid.uuid4(), max_age=demo_budget.WINDOW)
        return response


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def sign_out(request):
    # Links can be prefetched. Only a CSRF-checked form submission ends a session.
    if request.method == "POST":
        logout(request)
        return redirect(settings.LOGOUT_REDIRECT_URL)
    if not request.user.is_authenticated and not current_client(request):
        return redirect("login")
    return render(request, "registration/logout.html", {"demo": not request.user.is_authenticated})


def fiscal_years(client):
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
    return today, year, list(range(max(years), min(year - 4, min(years)) - 1, -1))


@never_cache
def home(request):
    client = current_client(request)
    if not client:
        if (
            request.user.is_authenticated
            and Client.objects.filter(
                owner=request.user, active=True, demo_until__isnull=True
            ).exists()
        ):
            return redirect("purchase")
        if request.user.is_staff:
            return redirect("/admin/")
        if request.user.is_authenticated:
            logout(request)
            return render(
                request,
                "registration/login.html",
                {"inactive": True, "form": CustomerLogin(request=request)},
                status=403,
            )
        return redirect("login")
    today, year, years = fiscal_years(client)
    thread = request.session.get("thread", {})
    messages = thread.get("messages", []) if thread.get("client") == client.pk else []
    return render(
        request,
        "workspace.html",
        {
            "client": client,
            "samples": samples.FILES if client.demo_until or settings.SHOW_SAMPLE_FILES else (),
            "expires": int(client.demo_until.timestamp()) if client.demo_until else "",
            "years": years,
            "messages": messages,
            "draft": active_draft(thread, client),
            "current_year": year,
            "exports": reports.EXPORTS,
            "plans": offered_plans(demo=bool(client.demo_until)),
            "checkout_enabled": razorpay.configured(),
            "test_mode": razorpay.test_mode(),
            "payments": client.payment_set.filter(test_mode=razorpay.test_mode())
            .select_related("plan")
            .prefetch_related("paymentevent_set")
            .order_by("-created"),
            "ai_enabled": bool(settings.OPENAI_CHAT_API_KEY),
            "demo_notice": demo_budget.notice(client)
            if client.demo_until and settings.OPENAI_CHAT_API_KEY
            else "",
            "today": today,
        },
    )


@require_POST
def start_demo(request):
    if request.user.is_authenticated:
        return redirect("home")
    client = current_client(request)
    if not client:
        # This signed cookie reuses only the allowance. It grants no access to books.
        from .security import network

        client = demo.create_demo(budget_cookie(request), network(request))
        request.session.flush()
        request.session["demo_id"] = client.pk
        request.session.set_expiry(client.demo_until)
        vectors.sync(client)
    response = redirect("home")
    if client.demo_budget_id:
        set_budget_cookie(response, client.demo_budget_id, expires=client.demo_until)
    return response


@require_POST
@workspace
def upload(request, client):
    try:
        if len(request.FILES.getlist("file")) != 1 or len(request.FILES) != 1:
            raise imports.ImportIssue("Choose one file.")
        result = jobs.start(client, request.FILES["file"], request.POST.get("review") == "1")
        return JsonResponse(result, status=202 if result["status"] != "posted" else 200)
    except demo_budget.BudgetError as exc:
        return JsonResponse({"error": str(exc)}, status=429)
    except imports.ImportIssue as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except Exception as exc:
        log.warning("Import failed (%s)", type(exc).__name__)
        return JsonResponse(
            {"error": "Import failed. Check the file and OpenAI configuration."}, status=502
        )


def active_draft(thread, client):
    draft = thread.get("draft")
    if (
        thread.get("client") == client.pk
        and draft
        and timezone.now().timestamp() - draft["created"] < 900
    ):
        return draft


@require_POST
@workspace
def transcribe(request, client):
    if not settings.OPENAI_CHAT_API_KEY:
        return JsonResponse({"error": "Server transcription is not configured."}, status=503)
    if len(request.FILES) != 1 or len(request.FILES.getlist("audio")) != 1:
        return JsonResponse({"error": "Send a single voice recording."}, status=400)
    try:
        return JsonResponse({"text": voice.transcribe(request.FILES["audio"], client=client)})
    except demo_budget.BudgetError as exc:
        return JsonResponse({"error": str(exc)}, status=429)
    except voice.VoiceError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except Exception as exc:
        log.warning("Transcription failed (%s)", type(exc).__name__)
        return JsonResponse(
            {"error": "Could not transcribe this recording. Try again or type your message."},
            status=502,
        )


@require_POST
@workspace
def chat(request, client):
    thread = request.session.get("thread", {})
    if thread.get("client") != client.pk:
        thread = {"client": client.pk, "messages": []}
    messages = thread["messages"]
    draft = active_draft(thread, client)
    action = request.POST.get("action", "")
    question = request.POST.get("question", "").strip()
    try:
        if action:
            key = request.POST.get("draft_id", "")
            if action == "save" and messages and key and messages[-1].get("saved_id") == key:
                return JsonResponse(messages[-1])
            if action not in ("save", "cancel") or not draft or draft["id"] != key:
                return JsonResponse(
                    {"error": "This entry expired or changed. Please start again."}, status=409
                )
            if action == "cancel":
                thread.pop("draft", None)
                request.session["thread"] = thread
                return JsonResponse(
                    {"answer": "Entry cancelled. Nothing was saved.", "evidence": []}
                )
            result = entries.save(client, draft, request.POST)
            question = draft["question"]
            result["saved_id"] = key
            context = ""
            thread.pop("draft", None)
        else:
            if not 1 <= len(question) <= 600:
                return JsonResponse(
                    {"error": "Send a message of up to 600 characters."}, status=400
                )
            candidate = entries.preview(question, client)
            if candidate:
                thread["draft"] = candidate
                request.session["thread"] = thread
                return JsonResponse(
                    {
                        "answer": "Review your entry before saving.",
                        "evidence": [],
                        "draft": candidate,
                    }
                )
            previous = next((m["context"] for m in reversed(messages) if m.get("context")), "")
            if not messages:
                previous = request.POST.get("previous", "")[:600]
            context = questions.followup(question, previous)
            result = assistant.ask(client, context, previous)
        messages.append(dict(question=question, context=context, **result))
        thread["messages"] = messages[-12:]
        request.session["thread"] = thread
        return JsonResponse(result)
    except demo_budget.BudgetError as exc:
        return JsonResponse({"error": str(exc)}, status=429)
    except (entries.EntryError, imports.ImportIssue) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except ValueError:
        return JsonResponse(
            {"error": "Check the amount and date. Use a date such as 2025-04-30."}, status=400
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
    if not (client.demo_until or settings.SHOW_SAMPLE_FILES):
        raise Http404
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
    if "voucher" in bill.source_type:
        kind = bill.source_type.replace("_", "-")
    reference = slugify(bill.number) or bill.pk
    return download(reports.bill_pdf(client, bill, day), f"{bill.pk}-{kind}-{reference}.pdf")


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
def update(request, client, pk):
    try:
        return JsonResponse(
            actions.apply(client, pk, request.POST, request.user.get_username() or "Demo")
        )
    except (ValidationError, ValueError) as error:
        return JsonResponse(
            {"error": error.messages[0] if isinstance(error, ValidationError) else str(error)},
            status=400,
        )


@never_cache
@require_GET
@workspace
def details(request, client, pk):
    today = timezone.localdate()
    bill = books.balance_rows(client, today).filter(pk=pk).first()
    if not bill:
        bill = get_object_or_404(books.balance_rows(client, today, future=True), pk=pk)
    return JsonResponse(
        dict(
            bill=books.serialize(bill, today),
            disputes=list(bill.disputes.order_by("pk").values()),
            payments=list(bill.settlements.order_by("pk").values()),
            lines=list(bill.lines.order_by("pk").values()),
            tax=bill.tax,
            discount=bill.discount,
            operations=list(
                bill.operations.order_by("-pk").values("action", "actor", "created", "detail")
            ),
        )
    )


@never_cache
@require_GET
@workspace
def history(request, client):
    rows = client.importjob_set.defer("payload").order_by("-pk")

    corrections = (
        Operation.objects.filter(
            bill__party__client=client,
            bill__document__client=client,
            action__in=["void", "reverse"],
        )
        .order_by("-pk")
        .values("bill__number", "action", "created", "actor", "detail")
    )
    return JsonResponse({"jobs": [jobs.summary(j) for j in rows], "corrections": list(corrections)})


@never_cache
@require_http_methods(["GET", "POST"])
@workspace
def job(request, client, pk):
    obj = get_object_or_404(ImportJob, client=client, pk=pk)
    if request.method == "POST":
        cancel = request.POST.get("action") == "cancel"
        if not cancel and request.POST.get("confirm") != "yes":
            return JsonResponse({"error": "Review and confirm the import."}, status=400)
        try:
            result = jobs.finish(client, pk, json.loads(request.POST.get("changes", "{}")), cancel)
            result["years"] = fiscal_years(client)[2]
            return JsonResponse(result)
        except (ValueError, imports.ImportIssue) as e:
            ImportJob.objects.filter(pk=pk, status="review").update(error=str(e))
            return JsonResponse({"error": str(e)}, status=400)
    if request.GET.get("errors") and obj.error:
        return download(
            obj.name + "\n" + obj.error, f"import-{pk}.txt", "text/plain; charset=utf-8"
        )
    return JsonResponse({**jobs.summary(obj), **obj.payload})


@never_cache
@require_GET
@login_required
def checkout_status(request, pk):
    # A new owner can check their own payment before the books are unlocked.
    purchase = get_object_or_404(
        Payment,
        client__owner=request.user,
        client__active=True,
        client__demo_until__isnull=True,
        test_mode=razorpay.test_mode(),
        pk=pk,
    )
    return JsonResponse({"status": purchase.status})
