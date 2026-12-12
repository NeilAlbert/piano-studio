import logging
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from accounts.models import User
from accounts.permissions import role_required
from catalog.models import LessonType
from content.models import SiteSettings

from .forms import ExceptionForm, RuleForm
from .models import AvailabilityException, AvailabilityRule
from .slots import free_slots, studio_instructor, studio_today

logger = logging.getLogger(__name__)

instructor_only = role_required(User.Role.INSTRUCTOR)
PREVIEW_DAYS = 7
PREVIEW_MINUTES = 60


def _page(request, rule_form=None, exception_form=None, status=200):
    instructor = request.user
    today = studio_today()
    preview = free_slots(instructor, today, today + timedelta(days=PREVIEW_DAYS - 1), PREVIEW_MINUTES)
    context = {
        "rules": AvailabilityRule.objects.filter(instructor=instructor),  # paused rules included
        "exceptions": AvailabilityException.objects.filter(instructor=instructor, date__gte=today),
        "rule_form": rule_form or RuleForm(initial={"start_time": "16:00", "end_time": "20:00"}),
        "exception_form": exception_form or ExceptionForm(),
        "preview": sorted(preview.items()),
        "preview_days": PREVIEW_DAYS,
        "preview_minutes": PREVIEW_MINUTES,
    }
    return render(request, "scheduling/availability.html", context, status=status)


@instructor_only
@require_GET
def availability(request):
    return _page(request)


@instructor_only
@require_POST
def add_rule(request):
    form = RuleForm(request.POST, instance=AvailabilityRule(instructor=request.user))
    if not form.is_valid():
        return _page(request, rule_form=form, status=400)
    rule = form.save()
    logger.info("availability rule added", extra={"rule_id": rule.pk, "instructor_id": request.user.pk})
    messages.success(request, f"Weekly window added: {rule}.")
    return redirect("scheduling:availability")


@instructor_only
@require_POST
def toggle_rule(request, pk):
    rule = get_object_or_404(AvailabilityRule, pk=pk, instructor=request.user)
    rule.active = not rule.active
    rule.save(update_fields=["active", "updated_at"])
    messages.success(request, f"{rule} {'resumed' if rule.active else 'paused'}.")
    return redirect("scheduling:availability")


@instructor_only
@require_POST
def delete_rule(request, pk):
    rule = get_object_or_404(AvailabilityRule, pk=pk, instructor=request.user)
    label = str(rule)
    rule.delete()
    messages.success(request, f"Weekly window removed: {label}.")
    return redirect("scheduling:availability")


@instructor_only
@require_POST
def add_exception(request):
    form = ExceptionForm(request.POST, instance=AvailabilityException(instructor=request.user))
    if not form.is_valid():
        return _page(request, exception_form=form, status=400)
    exc = form.save()
    messages.success(request, "Date blocked." if exc.type == exc.Type.BLOCKED else "Extra hours added.")
    return redirect("scheduling:availability")


@instructor_only
@require_POST
def delete_exception(request, pk):
    get_object_or_404(AvailabilityException, pk=pk, instructor=request.user).delete()
    messages.success(request, "Exception removed.")
    return redirect("scheduling:availability")


@login_required
@require_GET
def slots(request):
    """HTML fragment of free start times for one date and lesson type (used by the booking page)."""
    try:
        day = date.fromisoformat(request.GET.get("date", ""))
        lesson_type_id = int(request.GET.get("lesson_type", ""))
    except ValueError:
        return HttpResponseBadRequest("Invalid date or lesson type.")

    lesson_type = get_object_or_404(LessonType.objects.active().filter(program__active=True), pk=lesson_type_id)
    site = SiteSettings.load()
    context = {"day": day, "lesson_type": lesson_type, "slots": [], "note": ""}

    instructor = studio_instructor()
    if instructor is None:
        context["note"] = "Booking is temporarily closed."
    elif day > studio_today() + timedelta(days=site.booking_horizon_days):
        context["note"] = f"Bookings open up to {site.booking_horizon_days} days ahead."
    else:
        context["slots"] = free_slots(instructor, day, day, lesson_type.duration_minutes, site=site).get(day, [])
    return render(request, "scheduling/_slots.html", context)
