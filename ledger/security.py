"""Shared request throttles, session deadlines and metadata-only security events."""

import logging
import secrets
import time
from datetime import datetime, timezone

from django.conf import settings
from django.contrib.auth import logout
from django.db.models import F
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils.crypto import salted_hmac

from .models import SecurityCounter

log = logging.getLogger("managebills.security")


def private_id(value):
    return salted_hmac("managebills.security", value, algorithm="sha256").hexdigest()[:32]


def network(request):
    # REMOTE_ADDR is supplied by the ASGI server, never read a client-supplied header.
    return private_id(request.META.get("REMOTE_ADDR") or "local")


def consume(name, limit, seconds, amount=1):
    if seconds is None:
        now = datetime.now(timezone.utc)
        window = now.strftime("%Y%m")
        end = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=timezone.utc)
    else:
        window = int(time.time()) // seconds
        end = datetime.fromtimestamp((window + 1) * seconds, timezone.utc)
    key = f"{name}:{window}"
    if amount <= 0 or amount > limit:
        return None
    SecurityCounter.objects.bulk_create(
        [SecurityCounter(key=key, end=end)], update_conflicts=True, update_fields=["end"]
    )
    updated = SecurityCounter.objects.filter(pk=key, value__lte=limit - amount).update(
        value=F("value") + amount
    )
    return key if updated else None


def denied():
    return JsonResponse(
        {"error": "Too many requests. Please try again later."},
        status=429,
        headers={"Retry-After": "60", "Cache-Control": "no-store"},
    )


class RequestLimits:
    rules = {
        "login": (30, 600),
        "admin/login": (20, 600),
        "signup": (12, 900),
        "verify-email": (12, 600),
        "demo": (10, 1800),
        "upload": (20, 60),
        "chat": (45, 60),
        "chat/voice": (15, 60),
        "purchase": (20, 60),
        "pay": (30, 60),
        "checkout": (20, 60),
        "reports": (30, 60),
        "billing": (90, 60),
        "imports": (180, 60),
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path.strip("/")
        rule = path if path in self.rules else path.partition("/")[0]
        if rule in self.rules and (
            request.method == "POST" or rule in ("reports", "billing", "imports")
        ):
            ip = network(request)
            if not consume(f"ip:{rule}:{ip}", *self.rules[rule]):
                log.warning("throttle route=%s source=%s", rule, ip)
                return denied()
            if rule in ("login", "admin/login"):
                user = request.POST.get("username", "").strip().casefold()[:150]
                if user and not consume("login:" + private_id(user), 10, 600):
                    return denied()
        return self.get_response(request)


def expired(session):
    now = int(time.time())
    return (
        now - session.get("seen", now) >= settings.SESSION_IDLE_SECONDS
        or now - session.get("started", now) >= settings.SESSION_COOKIE_AGE
    )


class Protection:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.preview = settings.PREVIEW
        admin = request.path.startswith("/admin/")
        if request.user.is_authenticated:
            now = int(time.time())
            if expired(request.session) or (
                admin
                and now - request.session.get("admin_seen", now) >= settings.ADMIN_IDLE_SECONDS
            ):
                logout(request)
                return redirect("/admin/login/" if admin else "/login/")
            request.session.setdefault("started", now)
            field = "admin_seen" if admin else "seen"
            if now - request.session.get(field, 0) >= 60:
                request.session[field] = request.session["seen"] = now
        request.nonce = secrets.token_urlsafe(24)
        response = self.get_response(request)
        checkout = request.path.startswith("/pay/")
        gateway = " https://*.razorpay.com" if checkout else ""
        check = (
            " https://challenges.cloudflare.com"
            if settings.TURNSTILE_SITE_KEY and getattr(request, "captcha_page", False)
            else ""
        )
        response["Content-Security-Policy"] = (
            f"default-src 'self'; script-src 'self' 'nonce-{request.nonce}'{gateway}{check}; "
            f"style-src 'self' 'unsafe-inline'; img-src 'self' data:{gateway}; "
            f"connect-src 'self'{gateway}; frame-src 'self'{gateway}{check}; "
            "font-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
        )
        response["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
        if (
            (admin and request.method == "POST")
            or response.has_header("Content-Disposition")
            or response.status_code in (401, 403, 429)
        ):
            match = request.resolver_match
            log.info(
                "access actor=%s route=%s status=%s",
                request.user.pk,
                match.route if match else "unknown",
                response.status_code,
            )
        return response


def audit_login(sender, request, user=None, credentials=None, **kwargs):
    if user and request and hasattr(request, "session"):
        now = int(time.time())
        request.session.update({"started": now, "seen": now, "admin_seen": now})
    log.info(
        "authentication outcome=%s actor=%s",
        "success" if user else "failed",
        getattr(user, "pk", None),
    )


def audit_logout(sender, user, **kwargs):
    log.info("logout actor=%s", getattr(user, "pk", None))
