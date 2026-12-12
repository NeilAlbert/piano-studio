from django.contrib import admin

from .models import AvailabilityException, AvailabilityRule


@admin.register(AvailabilityRule)
class AvailabilityRuleAdmin(admin.ModelAdmin):
    list_display = ["__str__", "instructor", "active"]
    list_editable = ["active"]
    list_filter = ["active", "day_of_week", "instructor"]


@admin.register(AvailabilityException)
class AvailabilityExceptionAdmin(admin.ModelAdmin):
    list_display = ["date", "type", "hours_label", "reason", "instructor"]
    list_filter = ["type", "instructor"]
    date_hierarchy = "date"
