from django.contrib import admin

from .models import LessonType, Package, Program


class LessonTypeInline(admin.TabularInline):
    model = LessonType
    extra = 0
    fields = ["name", "duration_minutes", "price", "is_trial", "active"]


@admin.register(Program)
class ProgramAdmin(admin.ModelAdmin):
    list_display = ["name", "level", "age_group", "format", "active", "sort_order"]
    list_editable = ["active", "sort_order"]
    list_filter = ["active", "level", "age_group", "format"]
    search_fields = ["name", "description"]
    inlines = [LessonTypeInline]


@admin.register(LessonType)
class LessonTypeAdmin(admin.ModelAdmin):
    list_display = ["name", "program", "duration_minutes", "price", "is_trial", "active"]
    list_editable = ["price", "active"]
    list_filter = ["active", "is_trial", "program"]
    search_fields = ["name"]


@admin.register(Package)
class PackageAdmin(admin.ModelAdmin):
    list_display = ["name", "lesson_type", "lesson_count", "price", "validity_days", "active"]
    list_editable = ["price", "active"]
    list_filter = ["active"]
    search_fields = ["name"]
    autocomplete_fields = ["lesson_type"]
