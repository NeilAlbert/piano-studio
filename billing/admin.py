from django.contrib import admin, messages

from . import paystack
from .credits import activate
from .models import CreditLedgerEntry, PackagePurchase, Payment, Refund
from .payments import PaymentError, complete_refund, confirm, send_refund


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

    @admin.action(description="Activate selected (paid at the studio)", permissions=["change"])
    def activate_paid_offline(self, request, queryset):
        done = sum(activate(p) for p in queryset.select_related("package"))
        messages.success(request, f"{done} purchase(s) activated. Pending ones only; others were left alone.")


class RefundInline(admin.TabularInline):
    model = Refund
    extra = 0
    fields = ["amount", "reason", "status", "created_at", "processed_at"]
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ["reference", "user", "description", "amount", "currency", "status", "channel", "paid_at"]
    list_filter = ["status", "channel"]
    search_fields = ["reference", "user__email", "description"]
    date_hierarchy = "created_at"
    readonly_fields = [f.name for f in Payment._meta.fields]
    inlines = [RefundInline]
    actions = ["check_with_paystack"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description="Check selected with Paystack now", permissions=["change"])
    def check_with_paystack(self, request, queryset):
        for payment in queryset.exclude(status=Payment.Status.SUCCESSFUL):
            try:
                confirm(payment.reference)
            except paystack.PaystackError as exc:
                messages.error(request, f"{payment.reference}: Paystack couldn't be reached ({exc}).")
        messages.success(request, "Checked. Statuses above are now up to date.")


@admin.register(Refund)
class RefundAdmin(admin.ModelAdmin):
    list_display = ["payment", "booking", "amount", "reason", "status", "created_at", "processed_at"]
    list_filter = ["status"]
    search_fields = ["payment__reference", "payment__user__email", "reason"]
    autocomplete_fields = ["payment"]
    fields = ["payment", "booking", "amount", "reason", "status", "gateway_id", "note", "created_by", "processed_at"]
    readonly_fields = ["booking", "status", "gateway_id", "note", "created_by", "processed_at"]
    actions = ["send_through_paystack", "mark_refunded_by_hand"]

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        # Once created, a refund's payment and amount can't be edited (only approved or marked).
        return self.readonly_fields + (["payment", "amount", "reason"] if obj else [])

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    @admin.action(
        description="Send selected refunds through Paystack (money goes back to the payer)", permissions=["change"]
    )
    def send_through_paystack(self, request, queryset):
        for refund in queryset.select_related("payment"):
            try:
                send_refund(refund, request.user)
            except PaymentError as exc:
                messages.error(request, f"{refund}: {exc}")
            else:
                messages.success(request, f"{refund} sent to Paystack.")

    @admin.action(
        description="Mark selected as refunded by hand (cash, bank or Paystack dashboard)", permissions=["change"]
    )
    def mark_refunded_by_hand(self, request, queryset):
        for refund in queryset.exclude(status=Refund.Status.PROCESSED):
            complete_refund(refund, note=f"Refunded by hand, recorded by {request.user.email}")
        messages.success(request, "Marked as refunded.")
