"""Permission-aware views for the staff console."""

import csv
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.contrib import admin, messages
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, F, Q, Sum
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from . import approvals, razorpay
from . import payment_review as review
from .models import Bill, Client, Document, Payment, PaymentEvent, Plan, PurchaseRequest
from .services.journal import safe_text

NAV = [
    (
        "Workspace",
        [
            ("index", "Dashboard", "layout-dashboard"),
            ("ledger_client", "Clients", "users"),
            ("ledger_plan", "Plans", "layers"),
        ],
    ),
    (
        "Billing",
        [
            ("ledger_purchaserequest", "Purchase requests", "clipboard-list"),
            ("ledger_payment", "Payments", "credit-card"),
            ("ledger_paymentevent", "Payment events", "activity"),
            ("reports", "Reports", "chart-no-axes-combined"),
        ],
    ),
    (
        "Records",
        [
            ("ledger_bill", "Bills", "receipt-text"),
            ("ledger_document", "Documents", "files"),
            ("ledger_journalentry", "Journal entries", "book-open"),
            ("ledger_operation", "Bill activity", "history"),
        ],
    ),
    (
        "Administration",
        [
            ("auth_user", "Users", "user-round"),
            ("auth_group", "Groups", "shield-check"),
            ("otp_totp_totpdevice", "Authenticators", "key-round"),
            ("activity", "Audit log", "list-checks"),
        ],
    ),
]
STATUSES = [
    "pending",
    "authorized",
    "paid",
    "failed",
    "rejected",
    "held",
    "refunded",
    "disputed",
    "lost",
    "superseded",
]
CAPTURED = ["paid", "held", "disputed", "refunded", "lost"]
SORTS = {
    "date": "created",
    "amount": "amount",
    "client": "client__name",
    "status": "status",
    "plan": "plan__name",
}


def can(user, model):
    return user.has_perm(f"ledger.view_{model}") or user.has_perm(f"ledger.change_{model}")


def navigation(request, apps):
    included = {
        f"{app['app_label']}_{model['object_name'].lower()}"
        for app in apps
        for model in app["models"]
        if model.get("admin_url")
    }
    included.add("index")
    if "ledger_payment" in included:
        included.add("reports")
    if request.user.has_perm("admin.view_logentry"):
        included.add("activity")
    links = []
    for heading, items in NAV:
        group = []
        for key, name, icon in items:
            if key in included:
                route = key if key in ("index", "reports", "activity") else key + "_changelist"
                url = reverse("admin:" + route)
                active = request.path == url or (key != "index" and request.path.startswith(url))
                group.append({"name": name, "url": url, "icon": icon, "active": active})
        if group:
            links.append((heading, group))
    return links


def page(request, template, title, **context):
    return TemplateResponse(
        request,
        f"admin/{template}.html",
        {
            **admin.site.each_context(request),
            "title": title,
            "payment_headers": [
                ("client", "Client"),
                ("plan", "Plan"),
                ("date", "Date"),
                ("amount", "Amount"),
                ("status", "Status"),
            ],
            **context,
        },
    )


def orders():
    return Payment.objects.filter(client__demo_until__isnull=True).select_related("client", "plan")


def currency_options():
    return sorted(orders().values_list("currency", flat=True).distinct()) or ["INR"]


def period(request, register):
    today = timezone.localdate()
    span = request.GET.get("period", "all" if register else "30")
    if span == "custom":
        start = date.fromisoformat(request.GET.get("start", ""))
        end = date.fromisoformat(request.GET.get("end", ""))
        if start.year < 1900 or end > today or not 0 <= (end - start).days <= 365:
            raise ValueError
    elif span == "all" and register:
        return span, None, None
    elif span in ("7", "30", "90", "365"):
        start, end = today - timedelta(days=int(span) - 1), today
    else:
        raise ValueError
    return span, start, end


def midnight(day):
    return timezone.make_aware(datetime.combine(day, time.min))


def selected(request, register=False):
    params = request.GET
    span, start, end = period(request, register)
    currencies = currency_options()
    currency = params.get("currency", "INR" if "INR" in currencies else currencies[0])
    mode = params.get("mode", "test" if razorpay.test_mode() else "live")
    if mode not in ("test", "live") or currency not in currencies:
        raise ValueError
    query = orders().filter(test_mode=mode == "test", currency=currency)
    if start:
        query = query.filter(
            created__gte=midnight(start), created__lt=midnight(end + timedelta(days=1))
        )
    filters = dict(period=span, currency=currency, mode=mode)
    if start:
        filters.update(start=start.isoformat(), end=end.isoformat())
    if register:
        q = params.get("q", "").strip()[:100]
        status = params.get("status", "")
        if status == "review":
            query = query.filter(needs_review())
        elif status not in STATUSES and status:
            raise ValueError
        elif status:
            query = query.filter(status=status)
        if q:
            query = query.filter(
                Q(client__name__icontains=q)
                | Q(plan__name__icontains=q)
                | Q(razorpay_order_id__icontains=q)
                | Q(razorpay_payment_id__icontains=q)
                | Q(legacy_reference__icontains=q)
            )
        filters.update(q=q, status=status)
    order = params.get("sort", "-date")
    if order.lstrip("-") not in SORTS:
        order = "-date"
    column = ("-" if order.startswith("-") else "") + SORTS[order.lstrip("-")]
    return query.order_by(column, "-pk"), {
        **filters,
        "params": urlencode(filters),
        "sort": order,
        "statuses": STATUSES,
        "currencies": currencies,
        "today": timezone.localdate().isoformat(),
        "periods": [
            ("7", "Last 7 days"),
            ("30", "Last 30 days"),
            ("90", "Last 90 days"),
            ("365", "Last 365 days"),
            ("custom", "Custom range"),
        ],
    }


def needs_review():
    open_reviews = Payment.objects.filter(reviews__state__in=review.OPEN).values("pk")
    return Q(status__in=["authorized", "held", "disputed"]) | Q(pk__in=open_reviews)


def totals(query):
    sums = query.aggregate(
        gross=Sum("amount", filter=Q(status__in=CAPTURED)),
        refunds=Sum("refunded_cents"),
        lost=Sum("amount", filter=Q(status="lost")),
        lost_refunds=Sum("refunded_cents", filter=Q(status="lost")),
        count=Count("pk"),
        paid=Count("pk", filter=Q(status__in=CAPTURED)),
        awaiting=Count("pk", filter=Q(status__in=["pending", "authorized"])),
    )
    sums["gross"] = sums["gross"] or Decimal(0)
    sums["refunds"] = Decimal(sums["refunds"] or 0) / 100
    sums["losses"] = (sums["lost"] or 0) - Decimal(sums.pop("lost_refunds") or 0) / 100
    sums["net"] = sums["gross"] - sums["refunds"] - sums["losses"]
    return sums


def charts(query, filters):
    start, end = date.fromisoformat(filters["start"]), date.fromisoformat(filters["end"])
    days = (end - start).days + 1
    labels = [(start + timedelta(days=i)).strftime("%d %b") for i in range(days)]
    data = {
        "labels": labels,
        "gross": [0] * days,
        "refunds": [0] * days,
        "currency": filters["currency"],
    }
    # Avoid dependence on MySQL timezone tables for local-day grouping.
    for created, amount, refunded in (
        query.filter(status__in=CAPTURED)
        .values_list("created", "amount", "refunded_cents")
        .iterator()
    ):
        index = (timezone.localdate(created) - start).days
        data["gross"][index] += int(amount * 100)
        data["refunds"][index] += refunded
    return data


def client_stats():
    clients = Client.objects.filter(demo_until=None)
    active = clients.filter(active=True, requires_purchase=False)
    if not razorpay.test_mode():
        active = active.exclude(access_mode="test")
    plans = list(
        clients.values("plan__name").annotate(value=Count("id")).order_by("-value", "plan__name")
    )
    if len(plans) > 4:
        plans = plans[:3] + [{"plan__name": "Others", "value": sum(r["value"] for r in plans[3:])}]
    return {
        "active": active.count(),
        "clients": clients.count(),
        "distribution": [
            {"label": r["plan__name"] or "No plan", "value": r["value"]} for r in plans
        ],
    }


@require_GET
def dashboard(request):
    context = {}
    if can(request.user, "purchaserequest"):
        context["pending_requests"] = PurchaseRequest.objects.filter(
            status="pending",
            test_mode=approvals.test_mode(),
            client__active=True,
            client__demo_until__isnull=True,
            client__owner_id=F("owner_id"),
        ).count()
    if can(request.user, "client"):
        context.update(client_stats())
    if can(request.user, "payment"):
        try:
            query, filters = selected(request)
        except ValueError:
            return HttpResponseBadRequest(
                "Choose an available currency, mode and up to 366 days ending today or earlier."
            )
        context.update(
            **filters,
            totals=totals(query),
            trend=charts(query, filters),
            recent=query[:6],
            review_count=query.filter(needs_review()).count(),
        )
        if can(request.user, "paymentevent"):
            context["events"] = (
                PaymentEvent.objects.filter(payment__in=query)
                .select_related("payment__client")
                .order_by("-created")[:4]
            )
    return page(request, "overview", "Dashboard", **context)


def export(query):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="managebills-payments.csv"'
    response.write("\ufeff")
    out = csv.writer(response)
    out.writerow(
        [
            "Order date",
            "Client",
            "Plan",
            "Mode",
            "Order ID",
            "Payment ID",
            "Status",
            "Currency",
            "Order amount",
            "Captured",
            "Refunded",
            "Net",
            "Dispute",
        ]
    )
    for p in query.iterator():
        gross = p.amount if p.status in CAPTURED else Decimal(0)
        refund = Decimal(p.refunded_cents) / 100
        net = Decimal(0) if p.status == "lost" else gross - refund
        out.writerow(
            [
                timezone.localtime(p.created).isoformat(),
                safe_text(p.client.name),
                safe_text(p.plan.name),
                "test" if p.test_mode else "live",
                safe_text(p.razorpay_order_id or p.legacy_reference),
                safe_text(p.razorpay_payment_id),
                safe_text(p.status),
                p.currency,
                p.amount,
                f"{gross:.2f}",
                f"{refund:.2f}",
                f"{net:.2f}",
                safe_text(p.dispute_status),
            ]
        )
    return response


@require_GET
def payments(request, reports=False):
    if not can(request.user, "payment"):
        raise PermissionDenied
    try:
        query, context = selected(request, register=not reports)
    except ValueError:
        return HttpResponseBadRequest(
            "Invalid filters. Choose up to 366 days ending today or earlier."
        )
    if request.GET.get("export") == "csv":
        return export(query)
    context.update(totals=totals(query))
    if reports:
        context["trend"] = charts(query, context)
        context["by_status"] = query.values("status").annotate(value=Count("pk")).order_by("-value")
        context["by_plan"] = (
            query.values("plan__name")
            .annotate(
                count=Count("pk"),
                gross=Sum("amount", filter=Q(status__in=CAPTURED)),
                refunded=Sum("refunded_cents"),
            )
            .order_by("-gross")
        )
        return page(request, "reports", "Reports", **context)
    context["results"] = Paginator(query, 20).get_page(request.GET.get("page"))
    return page(request, "payments", "Payments", **context)


def audit(user, payment, text):
    LogEntry.objects.log_actions(
        user_id=user.pk, queryset=[payment], action_flag=CHANGE, change_message=text
    )


@require_http_methods(["GET", "POST"])
def payment_detail(request, pk):
    user = request.user
    if not can(user, "payment"):
        raise PermissionDenied
    if not pk.isdecimal() or len(pk) > 18:
        raise PermissionDenied
    payment = get_object_or_404(orders(), pk=pk)
    manage = user.has_perm("ledger.review_payment") or user.has_perm("ledger.refund_payment")
    if request.method == "POST":
        if not manage:
            raise PermissionDenied
        try:
            if request.POST.get("action") == "sync":
                review.sync(payment)
                audit(user, payment, "Synced the order with Razorpay.")
                messages.success(request, "Order checked against Razorpay.")
            else:
                form = review.Decision(request.POST)
                if not form.is_valid():
                    raise ValueError(
                        "Confirm the action, enter a valid amount and give a reason of 3–240 characters."
                    )
                attempt = review.reserve(payment, user, form.cleaned_data)
                review.execute(attempt)
                audit(
                    user,
                    payment,
                    f"{form.cleaned_data['action'].title()} · {attempt.state} · {form.cleaned_data['reason']}",
                )
                if attempt.state == "completed":
                    messages.success(
                        request,
                        {
                            "approve": "Payment captured.",
                            "reject": "Checkout rejected. No money was moved.",
                            "refund": "Refund confirmed.",
                        }[attempt.action],
                    )
                elif attempt.state == "failed":
                    messages.error(request, "The gateway declined the request.")
                else:
                    messages.warning(
                        request,
                        "Confirmation pending. Sync with Razorpay before taking any further action.",
                    )
        except (razorpay.GatewayError, TypeError):
            messages.error(request, "Razorpay could not verify the request. Sync again shortly.")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("admin:ledger_payment_change", payment.pk)
    return page(
        request,
        "payment_detail",
        f"Payment #{payment.pk}",
        payment=payment,
        events=payment.paymentevent_set.order_by("-created") if can(user, "paymentevent") else [],
        reviews=payment.reviews.order_by("-created")
        if manage or can(user, "paymentreview")
        else [],
        pending=payment.reviews.filter(state__in=review.OPEN).first() if manage else None,
        actions=review.available(payment, user) if manage else [],
        remaining=review.remaining(payment),
        connected=review.connected(payment),
        manage=manage,
        ticket=review.ticket(payment, user),
    )


@require_GET
def find(request):
    q = request.GET.get("q", "").strip()[:100]
    matches = []
    if q:
        for model, fields, label in [
            (Client, ["name", "owner__username"], "name"),
            (Plan, ["name"], "name"),
            (Payment, ["client__name", "razorpay_payment_id", "razorpay_order_id"], "client"),
            (Bill, ["number", "party__name"], "number"),
            (Document, ["name"], "name"),
            (User, ["username"], "username"),
        ]:
            manager = admin.site.get_model_admin(model)
            if manager.has_view_permission(request):
                condition = Q()
                for field in fields:
                    condition |= Q(**{field + "__icontains": q})
                for obj in manager.get_queryset(request).filter(condition).order_by("-pk")[:10]:
                    url = reverse(
                        f"admin:{model._meta.app_label}_{model._meta.model_name}_change",
                        args=[obj.pk],
                    )
                    matches.append(
                        (model._meta.verbose_name.title(), getattr(obj, label), obj.pk, url)
                    )
    return page(request, "find", "Search", q=q, matches=matches)


@require_GET
def activity(request):
    if not request.user.has_perm("admin.view_logentry"):
        raise PermissionDenied
    logs = LogEntry.objects.select_related("user", "content_type").order_by("-action_time")
    q = request.GET.get("q", "").strip()[:100]
    if q:
        logs = logs.filter(
            Q(user__username__icontains=q)
            | Q(object_repr__icontains=q)
            | Q(change_message__icontains=q)
        )
    return page(
        request,
        "activity",
        "Audit log",
        q=q,
        results=Paginator(logs, 25).get_page(request.GET.get("page")),
    )
