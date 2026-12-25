"""Small client for the Razorpay Orders and Payments APIs."""

import hmac
import re

import httpx
from django.conf import settings


class GatewayError(Exception):
    """A provider error safe to handle without returning provider data to the browser."""


def configured():
    if settings.PRODUCTION and not settings.RAZORPAY_KEY_ID.startswith("rzp_live_"):
        return False
    return bool(
        settings.RAZORPAY_KEY_ID.startswith(("rzp_test_", "rzp_live_"))
        and settings.RAZORPAY_KEY_SECRET
    )


def test_mode():
    return configured() and settings.RAZORPAY_KEY_ID.startswith("rzp_test_")


def request(method, path, **kwargs):
    if not configured():
        raise GatewayError
    try:
        response = httpx.request(
            method,
            "https://api.razorpay.com/v1/" + path,
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
            timeout=10,
            **kwargs,
        )
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise GatewayError from exc
    if not isinstance(data, dict):
        raise GatewayError
    return data


def create_order(payment):
    fields = {
        "amount": int(payment.amount * 100),
        "currency": payment.currency,
        # Razorpay receipts are unique per merchant, even across test databases.
        "receipt": f"mb-{payment.client.namespace.hex[:16]}-{payment.pk}",
        "partial_payment": False,
    }
    order = request("POST", "orders", json=fields)
    if (
        not re.fullmatch(r"order_[A-Za-z0-9]+", str(order.get("id", "")))
        or order.get("amount") != fields["amount"]
        or order.get("currency") != payment.currency
        or order.get("receipt") != fields["receipt"]
    ):
        raise GatewayError
    return order["id"]


def attempts(order_id):
    data = request("GET", f"orders/{order_id}/payments")
    if not isinstance(data.get("items"), list):
        raise GatewayError
    return data["items"]


def signed(body, signature, secret):
    if not secret or not re.fullmatch("[0-9a-f]{64}", signature):
        return False
    digest = hmac.digest(secret.encode(), body, "sha256").hex()
    return hmac.compare_digest(digest, signature)


def verify_checkout(order_id, form):
    """Use the stored order ID and independently fetch the signed payment."""
    payment_id = form.get("razorpay_payment_id", "")
    if (
        order_id != form.get("razorpay_order_id")
        or not re.fullmatch(r"pay_[A-Za-z0-9]+", payment_id)
        or not signed(
            f"{order_id}|{payment_id}".encode(),
            form.get("razorpay_signature", ""),
            settings.RAZORPAY_KEY_SECRET,
        )
    ):
        raise ValueError("Invalid checkout signature")
    entity = request("GET", f"payments/{payment_id}")
    if entity.get("id") != payment_id:
        raise GatewayError
    return entity
