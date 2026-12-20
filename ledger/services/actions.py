"""One operation per user intent. Keep originals for historical reports."""

import hashlib
import json
import uuid
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from ledger.models import Bill, Client, Operation

from .books import balance_rows


@transaction.atomic
def apply(client, pk, data, actor):
    now = timezone.localtime()
    today = now.date()
    client = get_object_or_404(Client.objects.select_for_update(), pk=client.pk)
    if not client.available:
        raise ValueError("Workspace expired.")
    original = get_object_or_404(
        Bill.objects.select_for_update(), party__client=client, document__client=client, pk=pk
    )
    action = data.get("action", "")
    reason = data.get("reason", "").strip()[:240]
    target = data.get("target", "")
    if len(target) > 20:
        raise ValueError("Invalid selection.")
    raw = data.get("amount", "")
    fingerprint = hashlib.sha256(json.dumps([action, raw, target, reason]).encode()).hexdigest()
    token = data.get("request_id")
    key = uuid.UUID(token) if token else uuid.uuid5(uuid.NAMESPACE_URL, fingerprint)
    previous = original.operations.filter(request_id=key).first()
    if previous:
        if previous.fingerprint != fingerprint:
            raise ValueError("This operation ID was already used for different details.")
        return {"updated": True, "replayed": True}
    client.check_period(today)
    bill = balance_rows(client, today).filter(pk=pk).first()
    if not bill:
        raise ValueError("Only active, issued bills can be updated.")
    detail = reason
    cases = bill.disputes.filter(resolved__isnull=True)
    if action == "resolve":
        if target == "all":
            if data.get("confirm") != "yes":
                raise ValueError("Confirm resolution of all open cases.")
        elif target.isdecimal():
            cases = cases.filter(pk=target)
        elif target or cases.count() != 1:
            raise ValueError("Select a dispute.")
        detail = "Cases " + ", ".join(map(str, cases.values_list("pk", flat=True)))
        if not cases.update(resolved=today):
            raise ValueError("No matching open case.")
    elif action in ("reverse", "void"):
        if not reason:
            raise ValueError("Enter a correction reason.")
        if action == "reverse":
            if not target.isdecimal() or not bill.settlements.filter(
                pk=target, reversed_on=None, date__lte=today
            ).update(reversed_on=today, reversed_time=now.time().replace(microsecond=0)):
                raise ValueError("Select an active payment.")
            detail = f"Settlement {target} · {reason}"
        else:
            if bill.paid or bill.disputed:
                raise ValueError("Reverse payments and resolve disputes before voiding.")
            bill.voided_on = today
            bill.voided_time = now.time().replace(microsecond=0)
            bill.save(update_fields=["voided_on", "voided_time"])
    elif action in ("pay", "dispute"):
        try:
            amount = Decimal(raw)
        except InvalidOperation:
            amount = Decimal(0)
        if (
            not amount.is_finite()
            or not 0 < amount <= bill.balance - bill.disputed
            or amount.as_tuple().exponent < -2
        ):
            raise ValueError("Enter a positive amount within the undisputed balance.")
        if action == "pay":
            if bill.issued == today and bill.issued_time and now.time() < bill.issued_time:
                raise ValueError("Payment precedes issue time.")
            row = bill.settlements.create(
                date=today, time=now.time().replace(microsecond=0), amount=amount
            )
        else:
            row = bill.disputes.create(opened=today, amount=amount, reason=reason)
        detail = f"#{row.pk} · {client.currency} {amount:.2f} {reason}"
    else:
        raise ValueError("Choose an action.")
    Operation.objects.create(
        bill=bill,
        action=action,
        actor=actor,
        request_id=key,
        fingerprint=fingerprint,
        detail=detail[:500],
    )
    return {"updated": True}
