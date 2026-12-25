"""Staff decisions on plan payments. The provider remains the source of money movements."""

import re
from decimal import Decimal

from django import forms
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from . import payments, razorpay
from .models import Client, Payment, PaymentReview

OPEN = ("pending", "unconfirmed")


class Decision(forms.Form):
    action = forms.ChoiceField(choices=[(a, a) for a in ("approve", "reject", "refund", "retry")])
    ticket = forms.CharField(max_length=512)
    reason = forms.CharField(min_length=3, max_length=240)
    amount = forms.DecimalField(
        max_digits=16, decimal_places=2, min_value=Decimal("0.01"), required=False
    )
    confirm = forms.BooleanField()


def remaining(payment):
    return payment.amount - Decimal(payment.refunded_cents) / 100


def snapshot(payment, user):
    last = payment.reviews.order_by("-pk").values_list("pk", "state").first()
    return f"{payment.pk}:{payment.updated.isoformat()}:{last}:{user.pk}"


def ticket(payment, user):
    return signing.TimestampSigner(salt="admin-review").sign(snapshot(payment, user))


def connected(payment):
    return bool(
        razorpay.configured()
        and payment.test_mode == razorpay.test_mode()
        and re.fullmatch(r"order_[A-Za-z0-9]+", payment.razorpay_order_id or "")
    )


def available(payment, user):
    if not connected(payment):
        return []
    actions = []
    pending = payment.reviews.filter(state__in=OPEN).first()
    if user.has_perm("ledger.review_payment") and not pending:
        if payment.status == "authorized":
            actions.append("approve")
        if payment.status in ("pending", "authorized", "failed"):
            actions.append("reject")
    if (
        user.has_perm("ledger.refund_payment")
        and payment.status in ("paid", "held")
        and remaining(payment) > 0
    ):
        if not pending:
            actions.append("refund")
        elif (
            pending.action == "refund" and pending.state == "unconfirmed" and not pending.reference
        ):
            actions.append("retry")
    return actions


def check_payment(payment):
    ref = payment.razorpay_payment_id
    if not re.fullmatch(r"pay_[A-Za-z0-9]+", ref):
        raise ValueError("Missing payment reference. Sync the order first.")
    data = razorpay.request("GET", f"payments/{ref}")
    if (
        data.get("id") != ref
        or data.get("order_id") != payment.razorpay_order_id
        or data.get("amount") != int(payment.amount * 100)
        or data.get("currency") != payment.currency
        or data.get("amount_refunded", 0) != payment.refunded_cents
    ):
        raise ValueError("Razorpay and the local order differ. Sync before continuing.")
    return data


@transaction.atomic
def reserve(payment, user, data):
    # Same lock order as checkout, webhooks and reconciliation. Commit before any money moves.
    Client.objects.select_for_update().get(pk=payment.client_id)
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    try:
        previous = signing.TimestampSigner(salt="admin-review").unsign(data["ticket"], max_age=600)
    except signing.BadSignature:
        previous = None
    if previous != snapshot(payment, user):
        raise ValueError(
            "The order changed or the confirmation expired. Review the current details."
        )
    action = data["action"]
    if action not in available(payment, user):
        raise PermissionDenied
    amount = data["amount"]
    if action in ("refund", "retry") and (not amount or amount > remaining(payment)):
        raise ValueError("Enter a refund amount within the remaining balance.")
    if action == "reject":
        # Do not close a payment already captured on another device.
        payments.reconcile(payment)
        if payment.status not in ("pending", "authorized", "failed"):
            raise ValueError("This order has settled. Sync it and review the payment.")
        payment.status = "rejected"
        payment.save(update_fields=["status", "updated"])
    else:
        current = check_payment(payment)
        expected = "authorized" if action == "approve" else "captured"
        if current.get("status") != expected or current.get("captured", expected == "captured") != (
            expected == "captured"
        ):
            raise ValueError("The gateway status changed. Sync the order before continuing.")
    if action == "retry":
        attempt = payment.reviews.get(action="refund", state="unconfirmed")
        if amount != attempt.amount or payment.refunded_cents != attempt.refunded_before:
            raise ValueError("Retry the original amount only.")
        attempt.state = "pending"
        attempt.save(update_fields=["state"])
        return attempt
    return PaymentReview.objects.create(
        payment=payment,
        actor=user.get_username(),
        reason=data["reason"],
        action=action,
        state="completed" if action == "reject" else "pending",
        amount=amount if action == "refund" else payment.amount,
        refunded_before=payment.refunded_cents,
    )


def refund_result(attempt, data):
    payment = attempt.payment
    reference = data.get("id", "")
    if (
        not isinstance(reference, str)
        or not re.fullmatch(r"rfnd_[A-Za-z0-9]{1,59}", reference)
        or (attempt.reference and reference != attempt.reference)
        or data.get("payment_id") != payment.razorpay_payment_id
        or data.get("amount") != int(attempt.amount * 100)
        or data.get("currency") != payment.currency
        or data.get("status") not in ("pending", "processed", "failed")
    ):
        raise razorpay.GatewayError
    attempt.reference = reference
    if data["status"] == "processed":
        # The authoritative amount is cumulative, including any prior partial refunds.
        entity = razorpay.request("GET", f"payments/{payment.razorpay_payment_id}")
        if entity.get("amount_refunded", 0) < attempt.refunded_before + int(attempt.amount * 100):
            raise razorpay.GatewayError
        payments.update_refund(payment, entity)
        attempt.state = "completed"
    else:
        attempt.state = data["status"]


def execute(attempt):
    payment = attempt.payment
    ref = payment.razorpay_payment_id
    if attempt.action == "reject":
        return
    try:
        if attempt.action == "approve":
            data = razorpay.request(
                "POST",
                f"payments/{ref}/capture",
                json={"amount": int(payment.amount * 100), "currency": payment.currency},
            )
            if data.get("id") != ref or data.get("status") != "captured":
                raise razorpay.GatewayError
            payments.record_event(payment, data)
            attempt.state = "completed"
        else:
            result = razorpay.request(
                "POST",
                f"payments/{ref}/refund",
                headers={"X-Refund-Idempotency": str(attempt.request_id)},
                json={
                    "amount": int(attempt.amount * 100),
                    "speed": "normal",
                    "receipt": attempt.request_id.hex,
                },
            )
            refund_result(attempt, result)
    except (ValueError, TypeError, razorpay.GatewayError):
        # A timeout is not proof of failure. Keep the reservation and original idempotency key.
        attempt.state = "unconfirmed"
    attempt.save(update_fields=["state", "reference"])


def sync(payment):
    if not connected(payment):
        raise ValueError("This order belongs to another gateway environment.")
    payments.reconcile(payment)
    for attempt in payment.reviews.filter(state__in=OPEN):
        if attempt.action == "approve":
            if payment.status in ("paid", "held", "refunded", "disputed", "lost"):
                attempt.state = "completed"
            elif payment.status == "failed" or (
                payment.status == "authorized"
                and timezone.now() - attempt.created > timezone.timedelta(minutes=2)
            ):
                attempt.state = "failed"
        elif attempt.reference:
            ref = payment.razorpay_payment_id
            refund_result(
                attempt, razorpay.request("GET", f"payments/{ref}/refunds/{attempt.reference}")
            )
        elif payment.refunded_cents >= attempt.refunded_before + int(attempt.amount * 100):
            # The cumulative amount alone cannot identify which request succeeded.
            result = razorpay.request("GET", f"payments/{payment.razorpay_payment_id}/refunds")
            for row in result.get("items", []):
                if row.get("receipt") == attempt.request_id.hex:
                    refund_result(attempt, row)
                    break
        elif timezone.now() - attempt.created > timezone.timedelta(minutes=2):
            attempt.state = "unconfirmed"
        attempt.save(update_fields=["state", "reference"])
