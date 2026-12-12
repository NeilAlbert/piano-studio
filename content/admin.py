from django.contrib import admin

from .models import FAQ, ContactMessage, SiteSettings, Testimonial


@admin.register(SiteSettings)
class SiteSettingsAdmin(admin.ModelAdmin):
    fieldsets = [
        (
            "Money & booking policy",
            {
                "fields": [
                    "currency_code",
                    "currency_symbol",
                    "cancellation_policy_hours",
                    "booking_horizon_days",
                    "max_series_weeks",
                    "min_notice_hours",
                    "slot_step_minutes",
                    "payment_hold_minutes",
                    "reminder_hours",
                ]
            },
        ),
        (
            "Contact",
            {
                "fields": [
                    "contact_email",
                    "contact_phone",
                    "address",
                    "hours",
                    "whatsapp_number",
                    "instagram_url",
                    "youtube_url",
                ]
            },
        ),
        (
            "Instructor profile",
            {
                "fields": [
                    "instructor_name",
                    "instructor_title",
                    "instructor_location",
                    "tagline",
                    "bio",
                    "philosophy",
                    "approach",
                    "credentials",
                    "experience",
                ]
            },
        ),
    ]

    def has_add_permission(self, request):
        return not SiteSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Testimonial)
class TestimonialAdmin(admin.ModelAdmin):
    list_display = ["student_name", "designation", "rating", "status", "sort_order", "created_at"]
    list_editable = ["status", "sort_order"]
    list_filter = ["status", "rating"]
    search_fields = ["student_name", "testimonial"]
    actions = ["publish", "hide"]

    @admin.action(description="Publish selected testimonials")
    def publish(self, request, queryset):
        queryset.update(status=Testimonial.Status.PUBLISHED)

    @admin.action(description="Hide selected testimonials")
    def hide(self, request, queryset):
        queryset.update(status=Testimonial.Status.HIDDEN)


@admin.register(FAQ)
class FAQAdmin(admin.ModelAdmin):
    list_display = ["question", "display_order", "active"]
    list_editable = ["display_order", "active"]
    list_filter = ["active"]
    search_fields = ["question", "answer"]


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    list_display = ["subject", "name", "email", "status", "created_at"]
    list_filter = ["status"]
    search_fields = ["name", "email", "subject", "message"]
    readonly_fields = ["name", "email", "phone", "subject", "message", "ip_hash", "created_at"]
    fields = ["status", "name", "email", "phone", "subject", "message", "created_at", "ip_hash"]
    actions = ["mark_read", "mark_replied", "mark_spam"]

    def has_add_permission(self, request):
        return False

    @admin.action(description="Mark as read")
    def mark_read(self, request, queryset):
        queryset.update(status=ContactMessage.Status.READ)

    @admin.action(description="Mark as replied")
    def mark_replied(self, request, queryset):
        queryset.update(status=ContactMessage.Status.REPLIED)

    @admin.action(description="Mark as spam")
    def mark_spam(self, request, queryset):
        queryset.update(status=ContactMessage.Status.SPAM)
