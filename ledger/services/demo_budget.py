"""Reserve the maximum cost in MySQL before each paid demo request."""

from django.db.models import F
from django.utils import timezone

from ledger.models import DemoBudget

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
UNPRICED = "This AI model is unavailable in the demo because its cost cannot be verified."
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
    if not active(client).filter(used_nusd__lte=LIMIT - minimum).exists():
        deny(client)


def deny(client):
    active(client).update(denied=True)
    raise BudgetError(notice(client) or INSUFFICIENT)


def request(client, ceiling, send, cost):
    # A conditional UPDATE protects the same allowance across concurrent workers.
    # Never hold a database lock across the network request.
    if ceiling <= 0 or not active(client).filter(used_nusd__lte=LIMIT - ceiling).update(
        used_nusd=F("used_nusd") + ceiling, denied=False
    ):
        deny(client)
    response = send()
    # A timeout, partial response or missing usage may still have been billed.
    # Leave the reservation charged unless the provider confirms a lower cost.
    usage = getattr(response, "usage", None)
    if usage is not None:
        actual = cost(usage)
        if actual is not None and 0 <= actual < ceiling:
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
