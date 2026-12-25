from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def amount(value, currency):
    prefix = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}.get(currency, currency + " ")
    return f"{prefix}{value or 0:,.2f}"


@register.filter
def major(value):
    return Decimal(value or 0) / 100


@register.filter
def initials(value):
    return "".join(part[0] for part in str(value).replace("-", " ").split()[:2]).upper()


@register.filter
def event_label(value):
    return str(value).replace(".", " ").replace("_", " ").capitalize()
