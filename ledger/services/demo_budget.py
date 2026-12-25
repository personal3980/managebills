"""Reserve the maximum cost in MySQL before every billable request."""

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from ledger.models import DemoBudget, SecurityCounter
from ledger.security import consume

# Billionths of a US dollar. Standard OpenAI pricing, checked 2026-12-25.
# https://developers.openai.com/api/docs/pricing
LIMIT = 200_000_000
COOKIE = "mb_demo_budget"
WINDOW = 30 * 60
REACHED = (
    "You've reached the $0.20 AI limit for this demo. "
    "You can still browse bills, view reports and download exports."
)
INSUFFICIENT = (
    "This request would exceed the demo's $0.20 AI limit. "
    "You can still browse bills, view reports and download exports."
)
UNPRICED = "This AI model is unavailable because its cost cannot be verified."
EXPIRED = "This demo's AI allowance has expired. Please return to the login page."


class BudgetError(Exception):
    pass


def active(client):
    return DemoBudget.objects.filter(pk=client.demo_budget_id, expires_at__gt=timezone.now())


def notice(client):
    if not client.demo_budget_id:
        return (
            "AI is unavailable because this demo started before the $0.20 limit was enabled. "
            "You can still browse bills and reports."
        )
    budget = active(client).first()
    if budget is None:
        return EXPIRED
    if budget.used_nusd >= LIMIT:
        return REACHED
    return INSUFFICIENT if budget.denied else ""


def require(client, model, supported, minimum=1):
    if model != supported:
        raise BudgetError(UNPRICED)
    if settings.BLOCK_AI:
        raise BudgetError("AI is temporarily disabled. Your books remain available.")
    if client.demo_until and not active(client).filter(used_nusd__lte=LIMIT - minimum).exists():
        deny(client)


def deny(client):
    active(client).update(denied=True)
    raise BudgetError(notice(client) or INSUFFICIENT)


CENT = 10_000_000


def windows(client):
    yield "global", settings.GLOBAL_AI_CENTS, 86400
    if client.demo_until:
        source = active(client).values_list("network_hash", flat=True).first()
        if source:
            yield "network:" + source, settings.DEMO_NETWORK_CENTS, 86400
    else:
        plan = client.plan
        yield f"client:{client.pk}", plan.daily_ai_cents if plan else 200, 86400
        yield f"monthly:{client.pk}", plan.monthly_ai_cents if plan else 2000, None


def request(client, ceiling, send, cost):
    """Reserve all limits together before network I/O, refund only confirmed savings."""
    if ceiling <= 0 or settings.BLOCK_AI:
        raise BudgetError("AI is currently unavailable.")
    keys = []
    try:
        with transaction.atomic():
            for name, cents, period in windows(client):
                key = consume("ai:" + name, cents * CENT, period, ceiling)
                if not key:
                    raise BudgetError(
                        "AI spending limit reached. Books and exports are still available."
                    )
                keys.append(key)
            if client.demo_until and not active(client).filter(
                used_nusd__lte=LIMIT - ceiling
            ).update(used_nusd=F("used_nusd") + ceiling, denied=False):
                raise OverflowError
    except OverflowError:
        deny(client)
    response = send()
    usage = getattr(response, "usage", None)
    if usage is not None:
        actual = cost(usage)
        if isinstance(actual, int) and 0 <= actual < ceiling:
            with transaction.atomic():
                for key in keys:
                    SecurityCounter.objects.filter(pk=key).update(
                        value=F("value") - (ceiling - actual)
                    )
                if client.demo_until:
                    active(client).update(used_nusd=F("used_nusd") - (ceiling - actual))
    return response


def chat_cost(inputs, outputs):
    # GPT-6 Luna standard service, caching disabled. Output includes reasoning.
    if inputs > 272_000:
        return inputs * 200 + outputs * 750
    return inputs * 100 + outputs * 500


def voice_cost(usage):
    if getattr(usage, "type", None) != "tokens":
        return None
    details = getattr(usage, "input_token_details", None)
    text = getattr(details, "text_tokens", None) or 0
    return (usage.input_tokens - text) * 3_000 + text * 1_250 + usage.output_tokens * 5_000
