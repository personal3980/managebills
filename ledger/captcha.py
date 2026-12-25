"""One use per browser and form. Live installations require managed verification."""

import base64
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
from django.conf import settings
from django.core import signing
from django.forms.utils import ErrorDict
from django.http import Http404, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.functional import cached_property
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .models import SecurityCounter
from .security import consume, denied, network

ACTIONS = {"signin", "signup", "admin_login", "admin_user", "admin_client"}
LIFETIME = 300
VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
RETRY = "Complete the security check again. The code was incorrect, expired or already used."


def signer(request, action):
    # Bind the random ticket to the browser without putting the CSRF secret in the HTML ticket.
    get_token(request)
    return signing.TimestampSigner(salt=f"captcha:{action}:{request.META['CSRF_COOKIE']}")


def local_code(ticket):
    value = salted_hmac("captcha-digits", ticket, algorithm="sha256").hexdigest()
    return f"{int(value, 16) % 1_000_000:06d}"


def challenge(request, action):
    request.captcha_page = True
    ticket = signer(request, action).sign(secrets.token_hex(20))
    result = {"ticket": ticket, "action": action, "sitekey": settings.TURNSTILE_SITE_KEY}
    if settings.TURNSTILE_SITE_KEY:
        result["binding"] = binding(ticket)
    else:
        from captcha.image import ImageCaptcha

        image = ImageCaptcha(width=214, height=64).generate(local_code(ticket))
        result["image"] = base64.b64encode(image.getvalue()).decode("ascii")
        result["audio"] = reverse("captcha-audio", args=[action]) + "?ticket=" + ticket
        result["refresh"] = reverse("captcha-refresh", args=[action])
    return result


def binding(ticket):
    return salted_hmac("captcha-binding", ticket, algorithm="sha256").hexdigest()


def valid_ticket(request, action, ticket):
    if action not in ACTIONS or not ticket or len(ticket) > 150:
        return False
    try:
        signer(request, action).unsign(ticket, max_age=LIFETIME)
        return True
    except signing.BadSignature:
        return False


def claim(request, action, ticket):
    if not valid_ticket(request, action, ticket):
        return False
    # The primary key makes redemption atomic even across simultaneous workers.
    _, created = SecurityCounter.objects.get_or_create(
        key="captcha:" + binding(ticket),
        defaults={"end": timezone.now() + timedelta(seconds=LIFETIME + 1)},
    )
    return created


def verify(request, action):
    ticket = request.POST.get("captcha_ticket", "")
    if not claim(request, action, ticket):
        return RETRY
    if not settings.TURNSTILE_SITE_KEY:
        answer = request.POST.get("captcha_code", "").strip()
        if settings.PRODUCTION and not settings.PREVIEW:
            return RETRY
        if not constant_time_compare(answer, local_code(ticket)):
            return RETRY
        return None

    token = request.POST.get("cf-turnstile-response", "")
    if not 1 <= len(token) <= 2048:
        return "Please complete the security check and try again."
    try:
        response = httpx.post(
            VERIFY_URL, data={"secret": settings.TURNSTILE_SECRET_KEY, "response": token}, timeout=5
        )
        response.raise_for_status()
        result = response.json()
    except (httpx.HTTPError, ValueError):
        return "Security check unavailable. Please try again shortly."
    if (
        not isinstance(result, dict)
        or result.get("success") is not True
        or result.get("hostname") != urlsplit("//" + request.get_host()).hostname
        or result.get("action") != action
        or result.get("cdata") != binding(ticket)
    ):
        return RETRY
    return None


class CaptchaForm:
    """Check before Django looks up a username, checks a password or consumes an OTP."""

    @cached_property
    def challenge(self):
        return challenge(self.request, self.captcha_action)

    def full_clean(self):
        if self.is_bound:
            error = verify(self.request, self.captcha_action)
            if error:
                self._errors = ErrorDict()
                self.cleaned_data = {}
                self.add_error(None, error)
                return
        super().full_clean()


@never_cache
@require_GET
def audio(request, action):
    ticket = request.GET.get("ticket", "")
    if settings.TURNSTILE_SITE_KEY or not valid_ticket(request, action, ticket):
        raise Http404
    if not consume("captcha-audio:" + network(request), 12, 300):
        return denied()
    from captcha.audio import AudioCaptcha

    return HttpResponse(
        bytes(AudioCaptcha().generate(local_code(ticket))), content_type="audio/wav"
    )


@never_cache
@require_POST
def refresh(request, action):
    if settings.TURNSTILE_SITE_KEY or action not in ACTIONS:
        raise Http404
    if not consume("captcha-refresh:" + network(request), 30, 300):
        return denied()
    claim(request, action, request.POST.get("captcha_ticket", ""))
    return JsonResponse(challenge(request, action))
