from django.contrib import admin, messages

from .credits import activate
from .models import CreditLedgerEntry, PackagePurchase


class LedgerInline(admin.TabularInline):
    model = CreditLedgerEntry
    extra = 0
    can_delete = False
    fields = ["created_at", "change", "reason", "booking"]
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(PackagePurchase)
class PackagePurchaseAdmin(admin.ModelAdmin):
    list_display = ["package", "user", "status", "credits_remaining", "expires_at", "created_at"]
    list_filter = ["status", "package"]
    search_fields = ["user__email", "package__name"]
    autocomplete_fields = ["user"]
    readonly_fields = ["credits_remaining", "activated_at", "created_at", "updated_at"]
    inlines = [LedgerInline]
    actions = ["activate_paid_offline"]

    @admin.action(description="Activate selected (paid at the studio)")
    def activate_paid_offline(self, request, queryset):
        done = sum(activate(p) for p in queryset.select_related("package"))
        messages.success(request, f"{done} purchase(s) activated. Pending ones only; others were left alone.")
