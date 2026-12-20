import stripe
from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .access import workspace
from .models import Client, Payment, PaymentEvent, Plan

CURRENCIES = {"INR", "USD", "EUR", "GBP", "CAD", "AUD", "SGD", "NZD", "AED"}


def configured():
    return bool(settings.STRIPE_SECRET_KEY and settings.STRIPE_WEBHOOK_SECRET)


def offered_plans():
    plans = Plan.objects.filter(active=True, currency__in=CURRENCIES, price__gt=0)
    if settings.STRIPE_SECRET_KEY and not settings.STRIPE_SECRET_KEY.startswith(
        ("sk_test_", "rk_test_")
    ):
        plans = plans.filter(test_only=False)
    return plans.order_by("price", "pk")


@require_POST
@workspace
def checkout(request, client, plan_id):
    if client.demo_until:
        return JsonResponse({"error": "Payments are disabled in demos."}, status=403)
    if not configured():
        return JsonResponse({"error": "Stripe has not been configured yet."}, status=503)
    plan = get_object_or_404(offered_plans(), pk=plan_id)
    try:
        return JsonResponse({"url": create_session(client, plan)})
    except stripe.StripeError:
        return JsonResponse({"error": "Could not start Stripe Checkout."}, status=502)


def create_session(client, plan):
    """Both first purchases and plan changes use the same database-priced checkout."""
    payment = Payment.objects.create(
        client=client, plan=plan, amount=plan.price, currency=plan.currency
    )
    meta = {"payment": str(payment.pk)}
    base = settings.SITE_URL + ("/purchase/?" if client.requires_purchase else "/?section=billing&")
    options = {"customer_email": client.owner.email} if client.requires_purchase else {}
    try:
        session = stripe.checkout.Session.create(
            api_key=settings.STRIPE_SECRET_KEY,
            mode="payment",
            idempotency_key=f"mb-{client.namespace}-{payment.pk}",
            **options,
            metadata=meta,
            payment_intent_data={"metadata": meta},
            line_items=[
                {
                    "quantity": 1,
                    "price_data": {
                        "currency": plan.currency.lower(),
                        "unit_amount": int(plan.price * 100),
                        "product_data": {"name": plan.name},
                    },
                }
            ],
            success_url=base + f"checkout=return&purchase={payment.pk}",
            cancel_url=base + f"checkout=cancel&purchase={payment.pk}",
        )
    except stripe.StripeError:
        payment.status = "failed"
        payment.save(update_fields=["status", "updated"])
        raise
    payment.stripe_id = session.id
    payment.save(update_fields=["stripe_id"])
    return session.url


EVENTS = {
    "checkout.session.completed": "paid",
    "checkout.session.async_payment_succeeded": "paid",
    "checkout.session.async_payment_failed": "failed",
    "checkout.session.expired": "expired",
    "payment_intent.payment_failed": "failed",
}


@transaction.atomic
def record_event(event):
    kind = event["type"]
    if kind not in EVENTS:
        return
    obj = event["data"]["object"]
    metadata = obj["metadata"] if "metadata" in obj else None
    key = metadata["payment"] if metadata and "payment" in metadata else None
    if not key or not str(key).isdigit():
        return
    client_id = Payment.objects.filter(pk=key).values_list("client_id", flat=True).first()
    if not client_id:
        return
    client = Client.objects.select_for_update().get(pk=client_id)
    payment = Payment.objects.select_for_update().filter(pk=key).first()
    if not payment or PaymentEvent.objects.filter(event_id=event["id"]).exists():
        return
    if kind.startswith("checkout.") and obj["id"] != payment.stripe_id:
        raise ValueError("Checkout ID mismatch")
    status = EVENTS[kind]
    if status == "paid":
        if obj["payment_status"] != "paid":
            return
        if (
            obj["amount_total"] != int(payment.amount * 100)
            or obj["currency"].upper() != payment.currency
        ):
            raise ValueError("Amount mismatch")
    PaymentEvent.objects.create(payment=payment, event_id=event["id"], kind=kind)
    if payment.status == "paid" or (payment.status == "failed" and status == "expired"):
        return
    payment.status = status
    payment.save()
    if (
        status == "paid"
        and not client.payment_set.filter(status="paid", pk__gt=payment.pk).exists()
    ):
        client.plan_id = payment.plan_id
        client.requires_purchase = False
        client.save(update_fields=["plan", "requires_purchase"])


@csrf_exempt
@require_POST
def webhook(request):
    if not settings.STRIPE_WEBHOOK_SECRET:
        return HttpResponse(status=503)
    try:
        event = stripe.Webhook.construct_event(
            request.body,
            request.headers.get("Stripe-Signature", ""),
            settings.STRIPE_WEBHOOK_SECRET,
        )
        record_event(event)
    except (ValueError, KeyError, stripe.SignatureVerificationError):
        return HttpResponse(status=400)
    return HttpResponse(status=200)


def reconcile(payment):
    """Use provider data only. A browser return URL cannot change access."""
    obj = stripe.checkout.Session.retrieve(payment.stripe_id, api_key=settings.STRIPE_SECRET_KEY)
    if obj["id"] != payment.stripe_id or obj["metadata"]["payment"] != str(payment.pk):
        raise ValueError("Session mismatch")
    if obj["payment_status"] == "paid":
        event = "completed"
    elif obj["status"] == "expired":
        event = "expired"
    else:
        return obj
    record_event(
        {
            "id": f"reconcile-{payment.pk}-{event}",
            "type": f"checkout.session.{event}",
            "data": {"object": obj},
        }
    )
    return obj
