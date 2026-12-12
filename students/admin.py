from django.contrib import admin

from .models import InstructorNote, ParentStudent, Student


class ParentInline(admin.TabularInline):
    model = ParentStudent
    extra = 0
    autocomplete_fields = ["parent"]


class NoteInline(admin.StackedInline):
    model = InstructorNote
    extra = 0
    fields = ["note", "author", "created_at"]
    readonly_fields = ["created_at"]


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ["full_name", "user", "skill_level", "preferred_format", "is_active"]
    list_filter = ["is_active", "skill_level", "preferred_format"]
    search_fields = ["first_name", "last_name", "user__email", "parent_links__parent__email"]
    autocomplete_fields = ["user"]
    inlines = [ParentInline, NoteInline]
