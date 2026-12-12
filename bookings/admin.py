from django.contrib import admin

from .models import Booking, BookingSeries


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ["start_at", "student", "lesson_type", "status", "payment_status", "payment_method", "amount"]
    list_filter = ["status", "payment_status", "payment_method", "lesson_type"]
    search_fields = ["student__first_name", "student__last_name", "booked_by__email"]
    date_hierarchy = "start_at"
    autocomplete_fields = ["student"]
    readonly_fields = [
        "package_purchase",
        "series",
        "booked_by",
        "reschedule_count",
        "rescheduled_at",
        "cancelled_at",
        "cancelled_by",
        "reminder_sent_at",
        "created_at",
        "updated_at",
    ]
    # Booking, cancelling and moving lessons go through the site so the rules (availability,
    # credits, policy) are always applied. The admin is for looking things up and fixing details.

    def has_add_permission(self, request):
        return False


@admin.register(BookingSeries)
class BookingSeriesAdmin(admin.ModelAdmin):
    list_display = ["student", "lesson_type", "start_date", "weeks", "status"]
    list_filter = ["status"]

    def has_add_permission(self, request):
        return False
