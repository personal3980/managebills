from django.contrib import admin

from .models import Bill, Client, Document, JournalEntry, Payment, PaymentEvent, Plan

admin.site.site_header = "ManageBills administration"


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ["name", "owner", "plan", "currency", "active"]
    list_filter = ["active", "plan"]
    search_fields = ["name", "owner__username"]
    actions = ["activate", "deactivate"]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(demo_until__isnull=True)

    def get_readonly_fields(self, request, obj=None):
        return ("currency",) if obj and obj.document_set.exists() else ()

    @admin.action(description="Activate clients")
    def activate(self, request, queryset):
        queryset.update(active=True)

    @admin.action(description="Deactivate clients")
    def deactivate(self, request, queryset):
        queryset.update(active=False)


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    list_display = ["name", "price", "currency", "active"]
    list_editable = ["price", "active"]


@admin.register(JournalEntry)
class JournalAdmin(admin.ModelAdmin):
    list_display = ["client", "date", "time", "debit", "credit", "amount", "memo"]
    list_filter = ["client", "date"]


class ReadOnly(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(ReadOnly):
    list_display = ["client", "plan", "amount", "currency", "status", "stripe_id", "updated"]
    list_filter = ["status", "plan"]
    search_fields = ["stripe_id", "client__name"]


@admin.register(PaymentEvent)
class EventAdmin(ReadOnly):
    list_display = ["event_id", "kind", "payment_id", "created"]
    list_filter = ["kind"]


@admin.register(Document)
class DocumentAdmin(ReadOnly):
    list_display = ["name", "client", "strategy", "created"]
    search_fields = ["name", "client__name"]


@admin.register(Bill)
class BillAdmin(ReadOnly):
    list_display = ["number", "party", "kind", "total", "issued", "due", "indexed"]
    search_fields = ["number", "party__name", "party__client__name"]
