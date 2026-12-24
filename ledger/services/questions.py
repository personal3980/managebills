"""Deterministic dates and exact identity matching shared by both planners."""

import calendar
import re
from datetime import date

from dateutil.relativedelta import relativedelta
from django.utils import timezone

MONTHS = {
    name.casefold(): i
    for group in (calendar.month_name, calendar.month_abbr)
    for i, name in enumerate(group)
    if i
}
MONTH_PATTERN = r"\b(" + "|".join(MONTHS) + r")\b"
FY = r"\b(?:fy|financial year|fiscal year)\s*(\d{4})(?:[-/](\d{2,4}))?\b"
ISO = r"\b(\d{4})-(\d\d)-(\d\d)\b"
RELATIVE = r"\b(last|next|this|previous|current)\s+(month|year|financial year|fiscal year)\b"
IDENTIFIER = r"\b(?:invoice|bill|voucher)(?:\s+(?:no\.?|number|id|ref))?\s*#?\s+([\w][\w./-]*)"
# Unrecognized words must stay a constraint, including unknown customer names.
GENERIC = set(
    """
    the a an and or is are was were be of in to from for as by on with during between
    through per about i we us me my our their they what which when how who much many do does
    did have has had show list find get give booked recorded receive received sent pay owed money
    still remain remaining total value values billed summary activity please period month
    end first last also individually each year right now until tell just only all amount
    amounts worth sum count largest biggest highest maximum max lowest smallest minimum min
    average avg mean grouped group every monthly yearly day party kind category date time
    today yesterday next this previous current financial fiscal fy at since up coming upcoming
    spent spending spend earned earning earnings earn
    scheduled projected expected open new opened resolved closed full fully issued settled
    paid payments payment receipts collections overdue past late due balance balances
    outstanding pending unpaid disputed dispute disputes payable payables receivable
    receivables customer customers supplier suppliers vendor vendors owe invoice invoices
    bill bills voucher vouchers no number id ref details detail status recurring sales
    purchases expense expenses asset assets income gross net profit loss trading account
    sheet liabilities equity capital cash stock revenue p l
    """.split()
) | set(MONTHS)


def followup(question, previous):
    if not previous or not re.match(
        r"(?i)^(?:and\b|what about\b|how about\b|last month|last year|this month)", question
    ):
        return question
    prior = re.sub(
        "|".join([FY, ISO, RELATIVE, MONTH_PATTERN, r"\b(?:\d{4}|today|yesterday)\b"]),
        "",
        previous,
        flags=re.I,
    )
    prior = re.sub(r"(?i)\b(?:as of|in|on|for|through|and)\s*[?. ]*$", "", prior)
    return (prior.strip(" ?.") + " " + question)[:600]


def period(plan, question, fiscal):
    q = question.lower()
    today = timezone.localdate()
    fy = re.search(FY, q)
    relative = re.search(RELATIVE, q)
    dates = [date(*map(int, parts)) for parts in re.findall(ISO, q)]
    month = re.search(MONTH_PATTERN, q)
    year = re.search(r"\b(1\d{3}|2\d{3})(?:-(\d\d))?\b", q)
    if fy:
        start = date(int(fy[1]), fiscal, 1)
        if fy[2] and int(fy[2]) not in {(start.year + 1) % 100, start.year + 1}:
            raise ValueError("Invalid fiscal year")
        end = start + relativedelta(years=1, days=-1)
    elif dates:
        start, end = dates[0], dates[-1]
    elif relative:
        shift = {"previous": -1, "last": -1, "next": 1}.get(relative[1], 0)
        if relative[2] == "month":
            start = today.replace(day=1) + relativedelta(months=shift)
            end = start + relativedelta(months=1, days=-1)
        else:
            first = 1 if relative[2] == "year" else fiscal
            start = date(today.year + shift - int(today.month < first), first, 1)
            end = start + relativedelta(years=1, days=-1)
    elif year or month:
        m = MONTHS[month[1]] if month else year[2]
        start = date(int(year[1]) if year else today.year, int(m or 1), 1)
        end = start + relativedelta(months=1 if m else 12, days=-1)
    elif "yesterday" in q:
        start = end = today - relativedelta(days=1)
    elif "today" in q:
        start = end = today
    else:
        return
    if start > end:
        raise ValueError("Invalid date range")
    snapshot = re.search(r"as of|as at|through|until", q) or (
        re.search(r"\bon\b", q)
        and plan.metric in {"balance", "overdue", "disputed", "balance_sheet"}
    )
    plan.as_of = min(today, end)
    if not snapshot:
        plan.start, plan.end = start, end
        if plan.metric in ("due", "overdue", "recurring"):
            plan.date_field = "due"


def number_in(question):
    explicit = re.search(IDENTIFIER, question, re.I)
    if explicit:
        value = explicit[1].rstrip(".")
        if value.lower() not in GENERIC:
            return value
    match = re.search(r"(?i)\b(?:(?:rcv|exp)-[0-9a-f]{12}|[a-z]+[-/]\d[\w/-]*)\b", question)
    if match:
        return match[0]
    bare = question.strip(" ?.!")
    return bare if re.fullmatch(r"\d{5,}", bare) else ""


def normal(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def constrain(plan, client, question, local):
    """Never turn a missing or ambiguous requested name into a workspace-wide total."""
    if plan.metric == "unknown":
        return
    number = number_in(question)
    if number:
        plan.number = number
    remaining = (
        question.casefold().replace(plan.number.casefold(), " ")
        if plan.number
        else question.casefold()
    )
    names = list(client.party_set.values_list("name", flat=True))
    text = " " + normal(remaining) + " "
    matches = [n for n in names if " " + normal(n) + " " in text]
    if matches:
        candidate = max(matches, key=lambda n: len(normal(n)))
        if not plan.party or normal(plan.party) in normal(candidate):
            plan.party = candidate
            if plan.metric == "notes":
                plan.metric = "lookup"
    if plan.metric == "notes":
        from ledger.models import Bill

        bare = question.strip(" ?.!")
        if not Bill.objects.filter(
            document__client=client, party__client=client, number__iexact=bare
        ).exists():
            return
        plan.metric, plan.number = "lookup", bare
        remaining = ""
    if local and not plan.party:
        text = re.sub(FY + "|" + ISO + r"|\b\d{4}(?:-\d\d)?\b", " ", remaining)
        partial = " ".join(w for w in re.findall(r"\w+", text) if w not in GENERIC)
        if partial and any(partial in normal(name) for name in names):
            plan.party = partial
    if plan.party:
        key = normal(plan.party)
        exact = [n for n in names if normal(n) == key]
        options = exact or [n for n in names if key and key in normal(n)]
        if len(options) > 1:
            plan.metric = "ambiguous"
            plan.terms = ", ".join(options[:5])
            return
        if len(options) == 1:
            pattern = r"(?<!\w)" + r"\W+".join(map(re.escape, key.split())) + r"(?!\w)"
            remaining = re.sub(pattern, " ", remaining)
            plan.party = options[0]
    residual = re.sub(FY + "|" + ISO + r"|\b\d{4}(?:-\d\d)?\b", " ", remaining)
    words = [w for w in re.findall(r"\w+", residual) if w not in GENERIC]
    if local and words and plan.category in ("expense", "income") and not plan.terms:
        plan.terms = " ".join(words)
    if (
        words
        and (
            local
            or re.search(r"\b(?:for|from|customer|supplier|vendor|party|invoice|bill)\s+", residual)
        )
        and not plan.terms
    ):
        # Preserve unknown names or unsupported constraints even when the planner omitted one.
        plan.terms = " ".join(words)
        if local or not plan.party:
            plan.metric = "unsupported"
