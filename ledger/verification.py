"""Purchasers verify their address with a short-lived, single-use code."""

import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from .models import EmailChallenge
from .security import consume, denied, private_id


def verified(user):
    return (
        not settings.VERIFY_EMAIL
        or EmailChallenge.objects.filter(user=user, email=user.email, verified=True).exists()
    )


def digest(user, code):
    return salted_hmac(
        "verify-email", f"{user.pk}:{user.email}:{code}", algorithm="sha256"
    ).hexdigest()


def send_code(user):
    if not consume("email:" + private_id(user.email.casefold()), 3, 1800):
        return "Please wait before requesting another code."
    code = f"{secrets.randbelow(10**6):06d}"
    EmailChallenge.objects.update_or_create(
        user=user,
        defaults=dict(
            email=user.email,
            verified=False,
            digest=digest(user, code),
            expires=timezone.now() + timedelta(minutes=10),
        ),
    )
    try:
        send_mail(
            "Verify your ManageBills account",
            f"Your verification code is {code}. It expires in ten minutes. Never share this code.",
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
        )
    except Exception:
        logging.getLogger("managebills.security").warning("email_delivery_failed actor=%s", user.pk)
        return "Could not send the code. Try again later."
    return "Check your email for a six-digit code."


@never_cache
@sensitive_post_parameters("code")
@login_required
def verify(request):
    user = request.user
    if verified(user):
        return redirect("purchase")
    message = "Request a verification code to continue."
    if request.method == "POST":
        if request.POST.get("resend"):
            message = send_code(user)
        else:
            if not consume(f"verify:{user.pk}", 6, 600):
                return denied()
            with transaction.atomic():
                item = (
                    EmailChallenge.objects.select_for_update()
                    .filter(user=user, email=user.email, expires__gt=timezone.now())
                    .first()
                )
                if item and constant_time_compare(
                    item.digest, digest(user, request.POST.get("code", ""))
                ):
                    item.digest = ""
                    item.expires = None
                    item.verified = True
                    item.save()
                    return redirect("purchase")
            message = "Incorrect or expired code."
    elif EmailChallenge.objects.filter(user=user, expires__gt=timezone.now()).exists():
        message = "Enter the six-digit code sent to your email."
    return render(request, "registration/verify.html", {"message": message})
