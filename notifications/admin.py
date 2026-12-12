from django.contrib import admin, messages

from .models import Notification
from .outbox import send


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ["created_at", "kind", "to_email", "status", "attempts", "sent_at", "last_error"]
    list_filter = ["status", "kind"]
    search_fields = ["to_email", "kind"]
    date_hierarchy = "created_at"
    readonly_fields = [f.name for f in Notification._meta.fields]
    actions = ["retry_now"]

    def has_add_permission(self, request):
        return False

    @admin.action(description="Retry selected now")
    def retry_now(self, request, queryset):
        queryset.exclude(status=Notification.Status.SENT).update(
            status=Notification.Status.PENDING, next_attempt_at=None
        )
        sent = sum(send(n.pk) for n in queryset)
        messages.success(request, f"{sent} email(s) sent.")
