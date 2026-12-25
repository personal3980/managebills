from django.contrib import admin

from .models import Bill, Client, Document, JournalEntry, Operation, Payment, PaymentEvent, Plan

admin.site.site_header = "ManageBills administration"


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ["name", "owner", "plan", "currency", "active", "requires_purchase"]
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
        from django.core.exceptions import PermissionDenied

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
    list_display = ["name", "price", "currency", "test_only", "active"]
    list_editable = ["price", "active"]


@admin.register(JournalEntry)
class JournalAdmin(admin.ModelAdmin):
    list_display = ["client", "date", "time", "debit", "credit", "amount", "memo"]
    list_filter = ["date"]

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


@admin.register(Payment)
class PaymentAdmin(ReadOnly):
    list_display = [
        "client",
        "plan",
        "amount",
        "currency",
        "status",
        "test_mode",
        "refunded_cents",
        "dispute_status",
        "razorpay_order_id",
        "razorpay_payment_id",
        "updated",
    ]
    list_filter = ["status", "test_mode", "plan"]
    search_fields = ["razorpay_order_id", "razorpay_payment_id", "legacy_reference", "client__name"]


@admin.register(PaymentEvent)
class EventAdmin(ReadOnly):
    client_path = "payment__client"
    list_display = ["event_id", "kind", "payment_id", "created"]
    list_filter = ["kind"]


@admin.register(Document)
class DocumentAdmin(ReadOnly):
    list_display = ["name", "client", "strategy", "created"]
    search_fields = ["name", "client__name"]


@admin.register(Bill)
class BillAdmin(ReadOnly):
    client_path = "party__client"
    list_display = ["number", "party", "kind", "total", "issued", "due", "indexed"]
    search_fields = ["number", "party__name", "party__client__name"]


@admin.register(Operation)
class OperationAdmin(ReadOnly):
    client_path = "bill__party__client"
    list_display = ["bill", "action", "actor", "detail", "created"]
    search_fields = ["bill__number", "actor"]
