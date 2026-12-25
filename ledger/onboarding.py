"""Self-service owners must finish a verified first purchase before opening the ledger."""

from django import forms
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from . import approvals, payments, razorpay, verification
from .captcha import CaptchaForm
from .models import Client


class SignupForm(CaptchaForm, UserCreationForm):
    captcha_action = "signup"
    business = forms.CharField(label="Business name", max_length=160)
    currency = forms.ChoiceField(
        label="Ledger currency",
        initial="INR",
        choices=[(c, c) for c in sorted(payments.CURRENCIES | {"CHF", "JPY"})],
    )
    email = forms.EmailField(label="Email address", max_length=254)

    class Meta(UserCreationForm.Meta):
        fields = ("business", "currency", "username", "email")

    def __init__(self, *args, request, **kwargs):
        self.request = request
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
    form = SignupForm(request.POST if request.method == "POST" else None, request=request)
    if request.method == "POST" and form.is_valid():
        try:
            owner = form.register()
        except IntegrityError:
            form.add_error("username", "That username is taken. Try another or sign in.")
        else:
            login(request, owner)
            if not verification.verified(owner):
                verification.send_code(owner)
                return redirect("verify-email")
            return redirect("purchase")
    return render(
        request,
        "registration/signup.html",
        {"form": form, "plans": payments.offered_plans(), "configured": razorpay.configured()},
    )


def begin_purchase(client, plan_id, quote):
    plan = payments.offered_plans().filter(pk=plan_id).first()
    if not plan or quote != f"{plan.currency} {plan.price:.2f}":
        raise ValueError("This plan has changed. Check the current price and choose again.")
    purchase = payments.start_order(client, plan, first_purchase=True)
    if not purchase:
        return None
    if purchase.status == "paid":
        return redirect("home")
    return redirect("pay", pk=purchase.pk)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def purchase(request):
    client = Client.objects.filter(owner=request.user, active=True, demo_until__isnull=True).first()
    if not client:
        return redirect("home")
    if not verification.verified(request.user):
        return redirect("verify-email")
    if not client.purchase_needed:
        return redirect("/?section=billing")

    configured = razorpay.configured()
    if request.method == "POST" and request.POST.get("action") == "request_approval":
        approvals.submit(client, request.user)
        return redirect("purchase")
    approval = approvals.current(client)
    if not approval or approval.status != "approved":
        return render(
            request,
            "registration/request_purchase.html",
            {
                "client": client,
                "approval": approval,
                "plans": payments.offered_plans(),
                "configured": configured,
                "approval_step": True,
            },
            status=403 if request.method == "POST" else 200,
        )
    error = ""
    latest = (
        payments.current_orders()
        .filter(client=client)
        .select_related("plan")
        .order_by("-pk")
        .first()
    )
    if request.method == "POST":
        if not configured:
            error = "Checkout is unavailable. Your account is saved."
        else:
            try:
                if request.POST.get("action") == "check" and latest:
                    payments.reconcile(latest)
                    if latest.status == "paid":
                        return redirect("home")
                    return redirect(f"/purchase/?checkout=return&purchase={latest.pk}")
                plan_id = request.POST.get("plan", "")
                if not plan_id.isdecimal() or len(plan_id) > 18:
                    raise ValueError("Choose an available plan.")
                response = begin_purchase(client, int(plan_id), request.POST.get("quote"))
                if response:
                    return response
                error = "Razorpay could not open checkout. Please try again."
            except ValueError as exc:
                error = str(exc)
            except razorpay.GatewayError:
                error = "Could not verify the previous checkout. Please try again."
            latest = (
                payments.current_orders()
                .filter(client=client)
                .select_related("plan")
                .order_by("-pk")
                .first()
            )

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
            "test_mode": razorpay.test_mode(),
            "latest": latest,
            "state": state,
            "error": error,
        },
    )
