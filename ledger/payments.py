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

from . import approvals, razorpay, verification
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
    owner_id = client.owner_id
    client = Client.objects.select_for_update().get(pk=client.pk)
    if client.owner_id != owner_id or (first_purchase and not approvals.approved(client)):
        raise ValueError("Request admin approval before purchasing a plan.")
    if not client.active or client.demo_until or client.purchase_needed != first_purchase:
        raise ValueError("This account has changed. Refresh the page.")
    latest = current_orders().filter(client=client).order_by("-pk").first()
    if latest and latest.status == "held":
        raise ValueError("Your last payment needs staff review. Please do not pay again.")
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
    if not verification.verified(request.user):
        return JsonResponse({"error": "Verify your email before checkout."}, status=403)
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
    if not created or payment.status in ("paid", "held", "refunded", "disputed", "lost"):
        return
    if status != "captured" and payment.status in ("superseded", "rejected"):
        return
    if (
        payment.status == "authorized"
        and status == "failed"
        and payment_id != payment.razorpay_payment_id
    ):
        return
    if status == "captured" and (
        payment.status == "rejected" or (client.purchase_needed and not approvals.approved(client))
    ):
        # A stale checkout can settle after a rejection or ownership change.
        payment.status = "held"
    else:
        payment.status = "paid" if status == "captured" else status
    payment.razorpay_payment_id = payment_id
    payment.save(update_fields=["status", "razorpay_payment_id", "updated"])
    if (
        payment.status == "paid"
        and not client.payment_set.filter(status="paid", pk__gt=payment.pk).exists()
    ):
        client.plan_id = payment.plan_id
        client.requires_purchase = False
        client.access_mode = "test" if payment.test_mode else "live"
        client.save(update_fields=["plan", "requires_purchase", "access_mode"])


def reconcile(payment):
    if not payment.razorpay_order_id or payment.test_mode != razorpay.test_mode():
        raise ValueError("Order not in the configured account mode")
    for entity in razorpay.attempts(payment.razorpay_order_id):
        if entity.get("status") == "refunded" or entity.get("amount_refunded"):
            if payment.razorpay_payment_id == entity.get("id"):
                update_refund(payment, entity)
            elif entity.get("status") == "captured":
                record_event(payment, entity)
                update_refund(payment, entity)
        else:
            record_event(payment, entity)
    payment.refresh_from_db()


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def pay(request, pk):
    if not verification.verified(request.user):
        return redirect("verify-email")
    purchase = get_object_or_404(
        current_orders().select_related("client", "plan"),
        pk=pk,
        client__owner=request.user,
        client__active=True,
        client__demo_until__isnull=True,
    )
    back = "/purchase/" if purchase.client.purchase_needed else "/?section=billing"
    if not razorpay.configured() or (
        purchase.client.purchase_needed and not approvals.approved(purchase.client)
    ):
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
            if purchase.client.purchase_needed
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
        if kind == "refund.processed" or kind.startswith("payment.dispute."):
            return after_sale(kind, event["payload"])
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
    except razorpay.GatewayError:
        return HttpResponse(status=503)
    except (KeyError, ValueError, TypeError, AttributeError):
        return HttpResponse(status=400)
    return HttpResponse(status=200)


def after_sale(kind, payload):
    """Fetch current state to tolerate duplicate, delayed or out-of-order notifications."""
    refund = kind == "refund.processed"
    entity = payload["refund" if refund else "dispute"]["entity"]
    ref = entity["payment_id"]
    if not re.fullmatch(r"pay_[A-Za-z0-9]+", ref):
        raise ValueError
    payment = current_orders().filter(razorpay_payment_id=ref).first()
    if not payment:
        return HttpResponse(status=503)  # capture may not yet have arrived
    if refund:
        update_refund(payment, razorpay.request("GET", f"payments/{ref}"))
    else:
        dispute_id = entity["id"]
        if not re.fullmatch(r"disp_[A-Za-z0-9]+", dispute_id):
            raise ValueError
        data = razorpay.request("GET", f"disputes/{dispute_id}")
        if data["payment_id"] != ref or data["id"] != dispute_id:
            raise ValueError
        state = data["status"]
        if state not in (
            "open",
            "under_review",
            "action_required",
            "won",
            "lost",
            "closed",
            "created",
        ):
            raise ValueError
        adjust(payment, dispute=state, reference=dispute_id)
    return HttpResponse(status=200)


def update_refund(payment, entity):
    amount = entity.get("amount_refunded")
    if (
        not payment.razorpay_payment_id
        or entity.get("id") != payment.razorpay_payment_id
        or entity.get("order_id") != payment.razorpay_order_id
        or entity.get("currency") != payment.currency
        or entity.get("amount") != int(payment.amount * 100)
        or not isinstance(amount, int)
        or not 0 < amount <= entity["amount"]
    ):
        raise ValueError("Invalid refund")
    adjust(payment, refunded=amount)


@transaction.atomic
def adjust(payment, *, refunded=None, dispute=None, reference=""):
    client = Client.objects.select_for_update().get(pk=payment.client_id)
    payment.refresh_from_db()
    if payment.status not in ("paid", "held", "refunded", "lost", "disputed"):
        raise ValueError("No captured payment")
    if refunded is not None:
        if refunded <= payment.refunded_cents:
            return
        payment.refunded_cents = refunded
        kind = "refund.processed"
        reference = str(refunded)
    else:
        if payment.dispute_status in ("lost", "won") and dispute != payment.dispute_status:
            return
        payment.dispute_status = dispute
        kind = "payment.dispute." + dispute
    PaymentEvent.objects.get_or_create(
        event_id=f"{payment.pk}-{kind}-{reference}", defaults={"payment": payment, "kind": kind}
    )
    rejected = (
        payment.status == "held"
        or payment.reviews.filter(action="reject", state="completed").exists()
    )
    if payment.refunded_cents == int(payment.amount * 100):
        payment.status = "refunded"
    elif payment.dispute_status == "lost":
        payment.status = "lost"
    elif payment.dispute_status not in ("", "won"):
        payment.status = "disputed"
    elif rejected:
        payment.status = "held"
    else:
        payment.status = "paid"
    payment.save(update_fields=["status", "dispute_status", "refunded_cents", "updated"])
    # Revert to an earlier valid purchase where possible. Never delete the books.
    if client.access_mode == ("test" if payment.test_mode else "live") and not rejected:
        eligible = current_orders().filter(client=client, status="paid").order_by("-pk").first()
        client.requires_purchase = eligible is None
        client.plan = eligible.plan if eligible else None
        client.save(update_fields=["plan", "requires_purchase"])
