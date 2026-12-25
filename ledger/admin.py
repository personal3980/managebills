import calendar

from django import forms
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.views.decorators.http import require_http_methods

from . import approvals, console
from .captcha import CaptchaForm
from .models import (
    Bill,
    Client,
    Document,
    JournalEntry,
    Operation,
    Payment,
    PaymentEvent,
    Plan,
    PurchaseRequest,
)
from .templatetags.console import initials, major

admin.site.site_header = "ManageBills administration"


class CheckCreation:
    def get_form(self, request, obj=None, **kwargs):
        base = super().get_form(request, obj, **kwargs)
        if obj is not None:
            return base

        class CheckedForm(CaptchaForm, base):
            captcha_action = self.captcha_action

        CheckedForm.request = request
        return CheckedForm


admin.site.unregister(User)


@admin.register(User)
class SecureUserAdmin(CheckCreation, UserAdmin):
    captcha_action = "admin_user"
    add_form_template = "admin/secure_add_user.html"


@admin.register(Client)
class ClientAdmin(CheckCreation, admin.ModelAdmin):
    captcha_action = "admin_client"
    add_form_template = "admin/secure_add_client.html"
    list_display = ["business", "plan", "currency", "access", "fiscal_start", "closed_through"]

    @admin.display(description="Client", ordering="name")
    def business(self, obj):
        return format_html(
            '<span class="person"><span class="avatar">{}</span><span>{}<small>{}</small></span></span>',
            initials(obj.name),
            obj.name,
            obj.owner or "Unassigned",
        )

    @admin.display(description="Year starts", ordering="fiscal_month")
    def fiscal_start(self, obj):
        return calendar.month_name[obj.fiscal_month]

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "fiscal_month":
            kwargs["widget"] = forms.Select(choices=list(enumerate(calendar.month_name))[1:])
            kwargs["label"] = "Year starts in"
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    list_select_related = ["owner", "plan"]
    list_per_page = 20
    fieldsets = [
        ("Workspace", {"fields": ("name", "owner", "currency")}),
        (
            "Plan and access",
            {
                "fields": ("active", "plan", "requires_purchase"),
                "description": "Deactivating a client blocks access and preserves their data. Purchases require a verified payment.",
            },
        ),
        (
            "Financial year",
            {
                "fields": ("fiscal_month", "closed_through"),
                "description": "Choose the first month of the year. Closing a financial year cannot be undone.",
            },
        ),
    ]

    @admin.display(description="Access", ordering="active")
    def access(self, obj):
        status = "Active" if obj.available else "Awaiting purchase" if obj.active else "Inactive"
        return format_html(
            '<span class="badge {}">{}</span>', "paid" if obj.available else "pending", status
        )

    list_filter = ["active", "requires_purchase", "plan"]
    search_fields = ["name", "owner__username"]
    actions = ["activate", "deactivate"]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(demo_until__isnull=True)

    def get_readonly_fields(self, request, obj=None):
        fields = ["requires_purchase"]
        if obj and obj.requires_purchase:
            fields.append("plan")
        if obj and obj.currency_locked:
            fields.append("currency")
        return fields

    @admin.action(permissions=["change"], description="Activate clients")
    def activate(self, request, queryset):
        self.set_active(request, queryset, True)

    def set_active(self, request, queryset, active):
        if not self.has_change_permission(request):
            raise PermissionDenied
        for client in queryset:
            client.active = active
            client.save(update_fields=["active"])
            self.log_change(request, client, "Activated" if active else "Deactivated")

    @admin.action(permissions=["change"], description="Deactivate clients")
    def deactivate(self, request, queryset):
        self.set_active(request, queryset, False)


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    list_display = [
        "name",
        "price",
        "currency",
        "daily_budget",
        "monthly_budget",
        "availability",
        "active",
    ]

    @admin.display(description="Daily AI limit", ordering="daily_ai_cents")
    def daily_budget(self, obj):
        return f"${major(obj.daily_ai_cents):,.2f}"

    @admin.display(description="Monthly AI limit", ordering="monthly_ai_cents")
    def monthly_budget(self, obj):
        return f"${major(obj.monthly_ai_cents):,.2f}"

    @admin.display(description="Availability", ordering="test_only")
    def availability(self, obj):
        return format_html(
            '<span class="mode {}">{}</span>',
            "test" if obj.test_only else "live",
            "Test only" if obj.test_only else "Standard",
        )

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name in ("daily_ai_cents", "monthly_ai_cents"):
            kwargs["label"] = db_field.name.split("_")[0].title() + " AI limit (US cents)"
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    list_filter = ["active", "test_only"]
    ordering = ["price"]
    search_fields = ["name"]
    fieldsets = [
        (
            "Plan details",
            {
                "fields": ("name", "price", "currency", "active", "test_only"),
                "description": "Price changes apply to new checkouts. Existing orders keep their original amount.",
            },
        ),
        (
            "AI spending limits",
            {
                "fields": ("daily_ai_cents", "monthly_ai_cents"),
                "description": "Enter amounts in US cents per client. Zero disables AI.",
            },
        ),
    ]
    list_editable = ["price", "active"]


@admin.register(JournalEntry)
class JournalAdmin(admin.ModelAdmin):
    list_display = ["client", "date", "time", "debit", "credit", "amount", "memo"]
    list_filter = ["date"]
    search_fields = ["memo", "client__name"]
    ordering = ["-date", "-time"]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(client__demo_until__isnull=True)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "client":
            kwargs["queryset"] = Client.objects.filter(demo_until__isnull=True)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ReadOnly(admin.ModelAdmin):
    list_per_page = 20
    list_select_related = True
    client_path = "client"

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(**{self.client_path + "__demo_until__isnull": True})
        )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PurchaseRequest)
class PurchaseRequestAdmin(ReadOnly):
    list_display = ("client", "owner", "email", "mode", "decision", "requested_at", "reviewed_by")
    list_filter = ("status", "test_mode")
    list_select_related = ("client", "owner")
    search_fields = ("client__name", "owner__username", "owner__email")
    actions = None

    @admin.display(ordering="owner__email")
    def email(self, obj):
        return obj.owner.email

    @admin.display(ordering="test_mode")
    def mode(self, obj):
        return "Test" if obj.test_mode else "Live"

    @admin.display(description="Status", ordering="status")
    def decision(self, obj):
        badge = {"approved": "paid", "declined": "rejected"}.get(obj.status, "pending")
        return format_html('<span class="badge {}">{}</span>', badge, obj.get_status_display())

    def has_change_permission(self, request, obj=None):
        return request.user.has_perm("ledger.change_purchaserequest") and (
            obj is None or obj.owner_id != request.user.pk
        )

    @method_decorator(require_http_methods(["GET", "POST"]))
    def change_view(self, request, object_id, form_url="", extra_context=None):
        if not self.has_view_permission(request):
            raise PermissionDenied
        item = self.get_object(request, object_id)
        if not item:
            raise Http404
        if request.method == "POST":
            decision = request.POST.get("decision")
            try:
                with transaction.atomic():
                    approvals.decide(item, request.user, decision)
                    self.log_change(request, item, f"Purchase request {decision}.")
            except ValueError as exc:
                return HttpResponseBadRequest(str(exc))
            self.message_user(
                request, f"Purchase request {decision} for {item.client}.", messages.SUCCESS
            )
            return redirect("admin:ledger_purchaserequest_changelist")
        return console.page(
            request,
            "purchase_request",
            f"Purchase request #{item.pk}",
            item=item,
            badge=self.decision(item),
            mode=self.mode(item),
            can_review=self.has_change_permission(request, item),
            current=approvals.current(item.client) == item
            and item.client.active
            and item.client.purchase_needed,
        )


@admin.register(Payment)
class PaymentAdmin(ReadOnly):
    def changelist_view(self, request, extra_context=None):
        return console.payments(request)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        return console.payment_detail(request, object_id)


@admin.register(PaymentEvent)
class EventAdmin(ReadOnly):
    client_path = "payment__client"
    list_display = ["kind", "order", "event_id", "created"]
    search_fields = ["event_id", "kind", "payment__client__name"]
    ordering = ["-created"]

    @admin.display(description="Payment", ordering="payment_id")
    def order(self, obj):
        return format_html(
            '<a href="{}">#{} · {}</a>',
            reverse("admin:ledger_payment_change", args=[obj.payment_id]),
            obj.payment_id,
            obj.payment.client,
        )

    list_filter = ["kind"]


@admin.register(Document)
class DocumentAdmin(ReadOnly):
    list_display = ["name", "client", "strategy", "created"]
    search_fields = ["name", "client__name"]


@admin.register(Bill)
class BillAdmin(ReadOnly):
    client_path = "party__client"
    list_filter = ["kind", "category", "issued"]
    list_display = ["number", "party", "kind", "total", "issued", "due", "category"]
    search_fields = ["number", "party__name", "party__client__name"]


@admin.register(Operation)
class OperationAdmin(ReadOnly):
    client_path = "bill__party__client"
    list_display = ["bill", "action", "actor", "detail", "created"]
    search_fields = ["bill__number", "actor"]
