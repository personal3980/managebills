from functools import wraps

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils import timezone

from .models import Client
from .services import demo_budget


def current_client(request):
    if request.user.is_authenticated:
        client = Client.objects.filter(
            owner=request.user, active=True, requires_purchase=False, demo_until__isnull=True
        ).first()
        return client if client and client.available else None
    demo_id = request.session.get("demo_id")
    if demo_id:
        return Client.objects.filter(pk=demo_id, active=True, demo_until__gt=timezone.now()).first()


def workspace(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        client = current_client(request)
        if not client:
            if request.method == "POST":
                return JsonResponse(
                    {"error": "Workspace expired or inactive. Sign in again."}, status=403
                )
            return redirect("login")
        response = view(request, client, *args, **kwargs)
        if client.demo_until and settings.OPENAI_CHAT_API_KEY:
            response["X-Demo-AI-Notice"] = demo_budget.notice(client)
        return response

    return wrapped
