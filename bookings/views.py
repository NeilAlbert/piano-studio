from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from accounts.models import User
from accounts.permissions import role_required
from billing import paystack
from billing.credits import usable_purchases
from catalog.models import LessonType
from core.ratelimit import allow
from scheduling.slots import free_slots, studio_instructor, studio_today
from students.access import manageable_students, own_student_profile

from . import services
from .forms import BookForm, CancelForm, FindTimesForm, RescheduleForm
from .models import Booking

members = role_required(User.Role.STUDENT, User.Role.PARENT)
staff = role_required(User.Role.INSTRUCTOR, User.Role.ADMIN)


def _slots_for(day: date, lesson_type: LessonType, exclude_booking_id=None):
    instructor = studio_instructor()
    if instructor is None:
        return [], "Booking is temporarily closed."
    found = free_slots(instructor, day, day, lesson_type.duration_minutes, exclude_booking_id=exclude_booking_id).get(
        day, []
    )
    return found, ""


def _initial_lesson_type(request):
    types = LessonType.objects.active().filter(program__active=True)
    for key, lookup in (("lesson_type", "pk"), ("program", "program_id")):
        value = request.GET.get(key, "")
        if value.isdigit():
            match = types.filter(**{lookup: int(value)}).order_by("is_trial", "duration_minutes").first()
            if match:
                return match
    return None


@members
@require_http_methods(["GET", "POST"])
def book(request):
    user = request.user
    own_student_profile(user)
    students = manageable_students(user)
    if not students.exists():
        messages.info(request, "Add your child's details first, then you can book lessons for them.")
        return redirect("students:list")

    context = {"slots": None, "note": "", "conflicts": []}
    if request.method == "POST":
        book_form = BookForm(request.POST, user=user, lesson_type=_posted_lesson_type(request))
        find_form = FindTimesForm(
            {
                "student": request.POST.get("student"),
                "lesson_type": request.POST.get("lesson_type"),
                "date": request.POST.get("date"),
            },
            user=user,
        )
        if not allow(request, f"book:{user.pk}", 10, 600):
            messages.error(request, "Too many booking attempts. Please wait a few minutes and try again.")
        elif book_form.is_valid():
            try:
                return _do_booking(request, book_form.cleaned_data)
            except services.SeriesConflict as exc:
                context["conflicts"] = exc.dates
                messages.error(request, str(exc))
            except services.BookingError as exc:
                messages.error(request, str(exc))
    else:
        wanted = request.GET.get("student", "")
        student = students.filter(pk=int(wanted)).first() if wanted.isdigit() else None
        initial = {
            "student": student or students.first(),
            "lesson_type": _initial_lesson_type(request),
            "date": studio_today(),
        }
        find_form = FindTimesForm(request.GET if "date" in request.GET else None, user=user, initial=initial)
        book_form = None

    if find_form.is_bound and find_form.is_valid():
        data = find_form.cleaned_data
        context["slots"], context["note"] = _slots_for(data["date"], data["lesson_type"])
        context["chosen"] = data
        context["purchases"] = usable_purchases(user, data["lesson_type"])
        if book_form is None:
            book_form = BookForm(
                user=user,
                lesson_type=data["lesson_type"],
                initial={
                    "student": data["student"],
                    "lesson_type": data["lesson_type"],
                    "method": "package_credit" if context["purchases"].exists() else "paystack",
                },
            )
    context.update({"find_form": find_form, "book_form": book_form})
    status = 400 if request.method == "POST" else 200
    return render(request, "bookings/book.html", context, status=status)


def _posted_lesson_type(request):
    value = request.POST.get("lesson_type", "")
    return LessonType.objects.filter(pk=int(value)).first() if value.isdigit() else None


def _do_booking(request, data):
    common = {
        "user": request.user,
        "student": data["student"],
        "lesson_type": data["lesson_type"],
        "start": data["start"],
        "method": data["method"],
        "purchase": data["purchase"] if data["method"] == Booking.PaymentMethod.PACKAGE_CREDIT else None,
        "notes": data["notes"],
    }
    if data["weeks"] > 1:
        series = services.book_series(weeks=data["weeks"], **common)
        first = series.bookings.order_by("start_at").first()
        messages.success(request, f"{series.weeks} weekly lessons booked, starting {first.start_at:%a %d %b at %H:%M}.")
        return (
            redirect("bookings:detail", pk=first.pk)
            if first.status == Booking.Status.PENDING
            else redirect("bookings:list")
        )
    booking = services.book(**common)
    if booking.status == Booking.Status.PENDING:
        messages.info(request, "Your lesson is reserved. Complete payment to confirm it.")
    else:
        messages.success(request, "Lesson booked and confirmed.")
    return redirect("bookings:detail", pk=booking.pk)


@members
def booking_list(request):
    now = timezone.now()
    services.release_expired_holds(now=now)  # so nobody is shown a hold that has run out
    mine = Booking.objects.filter(student__in=manageable_students(request.user)).select_related(
        "student", "lesson_type"
    )
    upcoming = list(mine.upcoming(now))
    history = mine.exclude(pk__in=[b.pk for b in upcoming]).order_by("-start_at")[:50]
    for b in upcoming:
        b.changeable = services.can_change(request.user, b, now)
    return render(request, "bookings/list.html", {"upcoming": upcoming, "history": history})


def _get_visible(request, pk) -> Booking:
    booking = get_object_or_404(Booking.objects.select_related("student", "lesson_type", "package_purchase"), pk=pk)
    if not services.can_view(request.user, booking):
        raise Http404
    return booking


@login_required
def booking_detail(request, pk):
    services.release_expired_holds()
    booking = _get_visible(request, pk)
    return render(
        request,
        "bookings/detail.html",
        {
            "booking": booking,
            "changeable": services.can_change(request.user, booking),
            "deadline": services.change_deadline(booking),
            "cancel_form": CancelForm(),
            "online": paystack.is_configured(),
        },
    )


@login_required
@require_POST
def cancel_booking(request, pk):
    booking = _get_visible(request, pk)
    form = CancelForm(request.POST)
    reason = form.cleaned_data["reason"] if form.is_valid() else ""
    try:
        booking = services.cancel(user=request.user, booking=booking, reason=reason)
    except services.BookingError as exc:
        messages.error(request, str(exc))
        return redirect("bookings:detail", pk=pk)
    msg = "Lesson cancelled."
    if booking.payment_method == Booking.PaymentMethod.PACKAGE_CREDIT:
        msg += " The credit is back on your package."
    elif booking.payment_status == Booking.PaymentStatus.PAID:
        msg += " The studio will arrange your refund."
    messages.success(request, msg)
    return redirect("bookings:detail", pk=pk)


@login_required
@require_http_methods(["GET", "POST"])
def reschedule_booking(request, pk):
    booking = _get_visible(request, pk)
    if not services.can_change(request.user, booking):
        messages.error(request, "This lesson can't be moved any more. Please contact the studio.")
        return redirect("bookings:detail", pk=pk)

    if request.method == "POST":
        form = RescheduleForm(request.POST)
        if form.is_valid():
            try:
                services.reschedule(user=request.user, booking=booking, new_start=form.cleaned_data["start"])
            except services.BookingError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Lesson moved.")
                return redirect("bookings:detail", pk=pk)
        else:
            messages.error(request, "Choose a time from the list.")

    try:
        day = date.fromisoformat(request.GET.get("date") or request.POST.get("date") or "")
    except ValueError:
        day = max(studio_today(), booking.start_at.date())
    slots, note = _slots_for(day, booking.lesson_type, exclude_booking_id=booking.pk)
    return render(
        request,
        "bookings/reschedule.html",
        {"booking": booking, "day": day, "slots": slots, "note": note, "today": studio_today()},
        status=400 if request.method == "POST" else 200,
    )


@staff
def instructor_bookings(request):
    now = timezone.now()
    lessons = Booking.objects.select_related("student", "lesson_type")
    return render(
        request,
        "bookings/instructor_list.html",
        {
            "upcoming": lessons.upcoming(now)[:100],
            "to_mark": lessons.filter(status=Booking.Status.CONFIRMED, start_at__lte=now).order_by("-start_at")[:50],
        },
    )


@staff
@require_POST
def set_outcome(request, pk):
    booking = get_object_or_404(Booking, pk=pk)
    try:
        services.set_outcome(user=request.user, booking=booking, status=request.POST.get("status", ""))
    except services.BookingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Marked {booking.get_status_display().lower()}.")
    return redirect("bookings:instructor_list")
