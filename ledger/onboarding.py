"""Self-service owners must finish a verified first purchase before opening the ledger."""

import stripe
from django import forms
from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from . import payments
from .models import Client


class SignupForm(UserCreationForm):
    business = forms.CharField(label="Business name", max_length=160)
    currency = forms.ChoiceField(
        label="Ledger currency",
        initial="INR",
        choices=[(c, c) for c in sorted(payments.CURRENCIES | {"CHF", "JPY"})],
    )
    email = forms.EmailField(label="Email address", max_length=254)

    class Meta(UserCreationForm.Meta):
        fields = ("business", "currency", "username", "email")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, label_suffix="", **kwargs)
        self.fields["business"].widget.attrs["autocomplete"] = "organization"
        self.fields["email"].widget.attrs["autocomplete"] = "email"
        self.fields["username"].widget.attrs.pop("autofocus", None)
        self.fields["password2"].label = "Confirm password"

    @transaction.atomic
    def register(self):
        owner = self.save()
        Client.objects.create(
            owner=owner,
            name=self.cleaned_data["business"],
            currency=self.cleaned_data["currency"],
            requires_purchase=True,
        )
        return owner


@sensitive_post_parameters("password1", "password2")
@never_cache
@require_http_methods(["GET", "POST"])
def signup(request):
    if request.user.is_authenticated:
        return redirect("purchase")
    form = SignupForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            owner = form.register()
        except IntegrityError:
            form.add_error("username", "That username is taken. Try another or sign in.")
        else:
            login(request, owner)
            return redirect("purchase")
    return render(
        request,
        "registration/signup.html",
        {"form": form, "plans": payments.offered_plans(), "configured": payments.configured()},
    )


@transaction.atomic
def begin_purchase(client, plan_id, quote):
    # Serialize clicks for this owner so retries never open competing checkouts.
    client = Client.objects.select_for_update().get(pk=client.pk)
    if not client.active or not client.requires_purchase:
        return redirect("home")
    plan = payments.offered_plans().filter(pk=plan_id).first()
    if not plan or quote != f"{plan.currency} {plan.price:.2f}":
        raise ValueError("This plan has changed. Check the current price and choose again.")
    previous = client.payment_set.exclude(stripe_id="").order_by("-pk").first()
    if previous and previous.status in ("pending", "failed"):
        session = payments.reconcile(previous)
        if session["payment_status"] == "paid":
            return redirect("home")
        if session["status"] == "complete" and previous.status == "pending":
            return redirect(f"/purchase/?checkout=return&purchase={previous.pk}")
        if session["status"] == "open":
            if (previous.plan_id, previous.amount, previous.currency) == (
                plan.pk,
                plan.price,
                plan.currency,
            ):
                return redirect(session["url"])
            stripe.checkout.Session.expire(previous.stripe_id, api_key=settings.STRIPE_SECRET_KEY)
            previous.status = "expired"
            previous.save(update_fields=["status", "updated"])
    try:
        return redirect(payments.create_session(client, plan))
    except stripe.StripeError:
        # Commit the unsuccessful attempt so an administrator can review it.
        return None


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def purchase(request):
    client = Client.objects.filter(owner=request.user, active=True, demo_until__isnull=True).first()
    if not client:
        return redirect("home")
    if not client.requires_purchase:
        return redirect("/?section=billing")

    configured = payments.configured()
    error = ""
    latest = client.payment_set.select_related("plan").order_by("-pk").first()
    if request.method == "POST":
        if not configured:
            error = "Checkout is unavailable. Your account is saved."
        else:
            try:
                if request.POST.get("action") == "check" and latest and latest.stripe_id:
                    payments.reconcile(latest)
                    return redirect(f"/purchase/?checkout=return&purchase={latest.pk}")
                plan_id = request.POST.get("plan", "")
                if not plan_id.isdecimal() or len(plan_id) > 18:
                    raise ValueError("Choose an available plan.")
                response = begin_purchase(client, int(plan_id), request.POST.get("quote"))
                if response:
                    return response
                error = "Stripe could not open checkout. Please try again."
            except ValueError as exc:
                error = str(exc)
            except (stripe.StripeError, KeyError):
                error = "Could not verify the previous checkout. Please try again."
            latest = client.payment_set.select_related("plan").order_by("-pk").first()

    state = ""
    if latest and str(latest.pk) == request.GET.get("purchase"):
        state = request.GET.get("checkout")
    return render(
        request,
        "registration/purchase.html",
        {
            "client": client,
            "plans": payments.offered_plans(),
            "configured": configured,
            "latest": latest,
            "state": state,
            "error": error,
        },
    )
