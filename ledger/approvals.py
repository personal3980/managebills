"""First checkout approval is scoped to the client, owner and payment environment."""

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from . import razorpay
from .models import Client, PurchaseRequest


def test_mode():
    if razorpay.configured():
        return razorpay.test_mode()
    return settings.PREVIEW or not settings.PRODUCTION


def current(client):
    return PurchaseRequest.objects.filter(
        client=client, owner_id=client.owner_id, test_mode=test_mode()
    ).first()


def approved(client):
    item = current(client)
    return bool(item and item.status == "approved")


@transaction.atomic
def submit(client, user):
    # Serialize double-clicks and concurrent tabs against the same workspace.
    client = Client.objects.select_for_update().get(pk=client.pk)
    if client.owner_id != user.pk or not client.active or client.demo_until:
        raise PermissionDenied
    if client.purchase_needed:
        item = current(client)
        if not item or item.status == "declined":
            PurchaseRequest.objects.create(client=client, owner=user, test_mode=test_mode())


@transaction.atomic
def decide(item, reviewer, decision):
    if not reviewer.has_perm("ledger.change_purchaserequest") or reviewer.pk == item.owner_id:
        raise PermissionDenied
    if decision not in ("approved", "declined"):
        raise ValueError("Choose Approve or Decline.")
    client = Client.objects.select_for_update().get(pk=item.client_id)
    if (
        not client.active
        or client.demo_until
        or not client.purchase_needed
        or current(client) != item
    ):
        raise ValueError("This request no longer matches the active account or payment mode.")
    updated = PurchaseRequest.objects.filter(pk=item.pk, status="pending").update(
        status=decision, reviewed_at=timezone.now(), reviewed_by=reviewer.get_username()
    )
    if not updated:
        raise ValueError("This request has already been reviewed.")
