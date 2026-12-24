"""One-time plan purchases. Only verified, captured payments unlock a workspace."""

import json
import re

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from . import razorpay
from .access import workspace
from .models import Client, Payment, PaymentEvent, Plan

CURRENCIES = {"INR", "USD", "EUR", "GBP", "CAD", "AUD", "SGD", "NZD", "AED"}


def offered_plans(*, demo=False):
    plans = Plan.objects.filter(active=True, currency__in=CURRENCIES, price__gt=0)
    if demo:
        plans = plans.filter(test_only=True)
    elif not razorpay.test_mode():
        plans = plans.filter(test_only=False)
    return plans.order_by("price", "pk")


def current_orders():
    return Payment.objects.filter(razorpay_order_id__isnull=False, test_mode=razorpay.test_mode())


@transaction.atomic
def start_order(client, plan, *, first_purchase):
    # Serialize retries across browser tabs, including the first purchase.
    client = Client.objects.select_for_update().get(pk=client.pk)
    if not client.active or client.demo_until or client.requires_purchase != first_purchase:
        raise ValueError("This account has changed. Refresh the page.")
    latest = current_orders().filter(client=client).order_by("-pk").first()
    if latest and latest.status in ("pending", "failed", "authorized"):
        reconcile(latest)
        if latest.status in ("paid", "authorized"):
            return latest
        if (latest.plan_id, latest.amount, latest.currency) == (plan.pk, plan.price, plan.currency):
            return latest

    purchase = Payment.objects.create(
        client=client,
        plan=plan,
        amount=plan.price,
        currency=plan.currency,
        test_mode=razorpay.test_mode(),
    )
    try:
        purchase.razorpay_order_id = razorpay.create_order(purchase)
    except razorpay.GatewayError:
        # Commit failed attempts for the administrator without logging secrets.
        purchase.status = "failed"
        purchase.save(update_fields=["status", "updated"])
        return None
    purchase.save(update_fields=["razorpay_order_id", "updated"])
    if latest and latest.status in ("pending", "failed"):
        latest.status = "superseded"
        latest.save(update_fields=["status", "updated"])
    return purchase


@require_POST
@workspace
def checkout(request, client, plan_id):
    if client.demo_until:
        return JsonResponse({"error": "Payments are disabled in demos."}, status=403)
    if not razorpay.configured():
        return JsonResponse({"error": "Checkout is unavailable."}, status=503)
    plan = get_object_or_404(offered_plans(), pk=plan_id)
    try:
        purchase = start_order(client, plan, first_purchase=False)
    except (razorpay.GatewayError, ValueError):
        purchase = None
    if not purchase:
        return JsonResponse({"error": "Could not open Razorpay Checkout. Try again."}, status=502)
    return JsonResponse({"url": reverse("pay", args=[purchase.pk])})


@transaction.atomic
def record_event(payment, entity, event_id=None):
    """All sources share the same validation, idempotency and entitlement rules."""
    if not isinstance(entity, dict):
        raise ValueError("Invalid payment")
    payment_id = entity.get("id", "")
    status = entity.get("status")
    if (
        not isinstance(payment_id, str)
        or not re.fullmatch(r"pay_[A-Za-z0-9]{1,60}", payment_id)
        or not payment.razorpay_order_id
        or entity.get("order_id") != payment.razorpay_order_id
        or payment.test_mode != razorpay.test_mode()
        or entity.get("amount") != int(payment.amount * 100)
        or entity.get("currency") != payment.currency
    ):
        raise ValueError("Payment details do not match the order")
    if status not in ("captured", "authorized", "failed"):
        return
    if status == "captured" and entity.get("captured") is False:
        raise ValueError("Inconsistent payment capture status")
    client = Client.objects.select_for_update().get(pk=payment.client_id)
    payment.refresh_from_db()
    kind = f"payment.{status}"
    _, created = PaymentEvent.objects.get_or_create(
        event_id=event_id or f"{kind}-{payment_id}",
        defaults={"payment": payment, "kind": kind},
    )
    if not created or payment.status == "paid":
        return
    if status != "captured" and payment.status == "superseded":
        return
    if (
        payment.status == "authorized"
        and status == "failed"
        and payment_id != payment.razorpay_payment_id
    ):
        return
    payment.status = "paid" if status == "captured" else status
    payment.razorpay_payment_id = payment_id
    payment.save(update_fields=["status", "razorpay_payment_id", "updated"])
    if (
        payment.status == "paid"
        and not client.payment_set.filter(status="paid", pk__gt=payment.pk).exists()
    ):
        client.plan_id = payment.plan_id
        client.requires_purchase = False
        client.save(update_fields=["plan", "requires_purchase"])


def reconcile(payment):
    if not payment.razorpay_order_id or payment.test_mode != razorpay.test_mode():
        raise ValueError("Order not in the configured account mode")
    for entity in razorpay.attempts(payment.razorpay_order_id):
        record_event(payment, entity)
    payment.refresh_from_db()


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def pay(request, pk):
    purchase = get_object_or_404(
        current_orders().select_related("client", "plan"),
        pk=pk,
        client__owner=request.user,
        client__active=True,
        client__demo_until__isnull=True,
    )
    back = "/purchase/" if purchase.client.requires_purchase else "/?section=billing"
    if not razorpay.configured():
        return redirect(back)
    if request.method == "POST":
        try:
            if request.POST.get("action") == "check":
                reconcile(purchase)
            else:
                entity = razorpay.verify_checkout(purchase.razorpay_order_id, request.POST)
                record_event(purchase, entity)
        except ValueError:
            return HttpResponse("Could not verify this payment.", status=400)
        except razorpay.GatewayError:
            return render(
                request,
                "registration/checkout.html",
                {"purchase": purchase, "back": back, "error": True},
                status=502,
            )
    if purchase.status == "paid":
        return redirect(
            "home"
            if purchase.client.requires_purchase
            else f"/?section=billing&checkout=return&purchase={pk}"
        )
    if request.method == "POST" or purchase.status not in ("pending", "failed"):
        return redirect(back)
    active_plan = offered_plans().filter(
        pk=purchase.plan_id, price=purchase.amount, currency=purchase.currency
    )
    if not active_plan.exists():
        return redirect(back)
    options = {
        "key": settings.RAZORPAY_KEY_ID,
        "order_id": purchase.razorpay_order_id,
        "amount": int(purchase.amount * 100),
        "currency": purchase.currency,
        "name": "ManageBills",
        "description": purchase.plan.name,
        "prefill": {"email": request.user.email},
    }
    response = render(
        request,
        "registration/checkout.html",
        {"purchase": purchase, "back": back, "options": options},
    )
    # Razorpay's bank simulator opens a separate window and returns to Checkout.
    response["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
    return response


@csrf_exempt
@require_POST
def webhook(request):
    secret = settings.RAZORPAY_WEBHOOK_SECRET
    if not secret or not razorpay.configured():
        return HttpResponse(status=503)
    if not razorpay.signed(request.body, request.headers.get("X-Razorpay-Signature", ""), secret):
        return HttpResponse(status=400)
    try:
        event = json.loads(request.body)
        kind = event["event"]
        if kind not in ("payment.captured", "payment.failed", "payment.authorized"):
            return HttpResponse(status=200)
        entity = event["payload"]["payment"]["entity"]
        if kind != "payment." + entity["status"]:
            return HttpResponse(status=400)
        order_id = entity.get("order_id")
        if order_id:
            payment = current_orders().filter(razorpay_order_id=order_id).first()
            if payment:
                event_id = request.headers.get("X-Razorpay-Event-Id", "")
                if len(event_id) > 200:
                    return HttpResponse(status=400)
                record_event(payment, entity, f"webhook-{event_id}" if event_id else None)
    except (KeyError, ValueError, TypeError):
        return HttpResponse(status=400)
    return HttpResponse(status=200)
