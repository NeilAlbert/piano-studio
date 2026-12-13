from datetime import datetime, time, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Min, Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.models import User
from accounts.permissions import role_required
from billing.credits import usable_purchases
from billing.models import Payment, Refund
from bookings.models import Booking
from bookings.services import release_expired_holds
from content.models import ContactMessage
from scheduling.models import AvailabilityException
from scheduling.slots import studio_instructor, studio_today, studio_tz
from students.access import is_staff_role, manageable_students
from students.models import InstructorNote, Student

from .calendar_view import month_grid, parse_day, week_grid
from .forms import NoteForm

members = role_required(User.Role.STUDENT, User.Role.PARENT)
staff = role_required(User.Role.INSTRUCTOR, User.Role.ADMIN)


def _local_day_range(day):
    tz = studio_tz()
    return datetime.combine(day, time.min, tzinfo=tz), datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)


def _month_start():
    return datetime.combine(studio_today().replace(day=1), time.min, tzinfo=studio_tz())


@members
@require_GET
def family_home(request):
    now = timezone.now()
    release_expired_holds(now=now)
    students = manageable_students(request.user)
    lessons = Booking.objects.filter(student__in=students).select_related("student", "lesson_type")
    upcoming = list(lessons.upcoming(now)[:6])
    credits = usable_purchases(request.user, now=now)
    return render(
        request,
        "dashboards/family.html",
        {
            "students": students,
            "upcoming": upcoming,
            "upcoming_count": lessons.upcoming(now).count(),
            "unpaid": [b for b in upcoming if b.status == Booking.Status.PENDING],
            "credits_left": credits.aggregate(total=Sum("credits_remaining"))["total"] or 0,
            "credits": credits,
            "recent": lessons.filter(start_at__lt=now).exclude(status=Booking.Status.PENDING).order_by("-start_at")[:5],
            "payments": Payment.objects.filter(user=request.user, status=Payment.Status.SUCCESSFUL)[:5],
        },
    )


@staff
@require_GET
def instructor_home(request):
    now = timezone.now()
    release_expired_holds(now=now)
    day_start, day_end = _local_day_range(studio_today())
    month_start = _month_start()
    lessons = Booking.objects.select_related("student", "lesson_type")
    month_lessons = lessons.filter(start_at__gte=month_start)
    return render(
        request,
        "dashboards/instructor.html",
        {
            "today": lessons.holding_time(now)
            .filter(start_at__gte=day_start, start_at__lt=day_end)
            .order_by("start_at"),
            "next_up": lessons.upcoming(now).filter(start_at__gte=day_end)[:8],
            "to_mark": lessons.filter(status=Booking.Status.CONFIRMED, end_at__lte=now).count(),
            "stats": {
                "students": Student.objects.filter(is_active=True).count(),
                "revenue": Payment.objects.filter(status=Payment.Status.SUCCESSFUL, paid_at__gte=month_start).aggregate(
                    total=Sum("amount")
                )["total"]
                or 0,
                "awaiting_payment": lessons.upcoming(now).filter(status=Booking.Status.PENDING).count(),
                "completed": month_lessons.filter(status=Booking.Status.COMPLETED).count(),
                "cancelled": month_lessons.filter(status=Booking.Status.CANCELLED).count(),
                "refunds_waiting": Refund.objects.filter(status=Refund.Status.REQUESTED).count(),
                "new_messages": ContactMessage.objects.filter(status=ContactMessage.Status.NEW).count(),
            },
        },
    )


@login_required
@require_GET
def calendar(request):
    """Lessons by month or week. Families see their own; the studio sees everyone's plus blocked dates."""
    user = request.user
    if is_staff_role(user):
        instructor = user if user.role == User.Role.INSTRUCTOR else studio_instructor()
        lessons = Booking.objects.filter(instructor=instructor) if instructor else Booking.objects.none()
        blocks = AvailabilityException.objects.filter(instructor=instructor) if instructor else None
        detail_name = "bookings:detail"
    else:
        lessons = Booking.objects.filter(student__in=manageable_students(user))
        blocks = None
        detail_name = "bookings:detail"
    lessons = lessons.select_related("student", "lesson_type")
    if request.GET.get("show") != "all":
        lessons = lessons.exclude(status=Booking.Status.CANCELLED)

    anchor = parse_day(request.GET.get("date"))
    mode = "week" if request.GET.get("view") == "week" else "month"
    grid = week_grid(anchor, lessons, blocks) if mode == "week" else month_grid(anchor, lessons, blocks)
    return render(
        request,
        "dashboards/calendar.html",
        {
            "mode": mode,
            "grid": grid,
            "anchor": anchor,
            "today": studio_today(),
            "detail_name": detail_name,
            "show_all": request.GET.get("show") == "all",
            "is_studio": is_staff_role(user),
        },
    )


@staff
@require_GET
def student_list(request):
    now = timezone.now()
    query = request.GET.get("q", "").strip()
    students = Student.objects.filter(is_active=True).prefetch_related("parents", "user")
    if query:
        students = students.filter(
            Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(parents__email__icontains=query)
            | Q(user__email__icontains=query)
        ).distinct()
    students = students.annotate(
        next_lesson=Min(
            "bookings__start_at", filter=Q(bookings__start_at__gte=now, bookings__status__in=Booking.BLOCKING)
        ),
        lessons_done=Count("bookings", filter=Q(bookings__status=Booking.Status.COMPLETED), distinct=True),
    ).order_by("first_name", "last_name")
    return render(request, "dashboards/students.html", {"students": students, "query": query})


@staff
@require_http_methods(["GET", "POST"])
def student_detail(request, pk):
    student = get_object_or_404(Student.objects.prefetch_related("parents__profile"), pk=pk)
    form = NoteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        InstructorNote.objects.create(student=student, author=request.user, note=form.cleaned_data["note"])
        messages.success(request, "Note saved.")
        return redirect("dashboards:student", pk=pk)
    now = timezone.now()
    lessons = student.bookings.select_related("lesson_type").order_by("-start_at")
    return render(
        request,
        "dashboards/student.html",
        {
            "student": student,
            "parents": student.parents.all(),
            "upcoming": lessons.upcoming(now),
            "history": lessons.filter(start_at__lt=now)[:30],
            "notes": student.instructor_notes.select_related("author"),
            "form": form,
        },
        status=400 if form.is_bound and not form.is_valid() else 200,
    )


@staff
@require_POST
def delete_note(request, pk, note_pk):
    note = get_object_or_404(InstructorNote, pk=note_pk, student_id=pk)
    if note.author_id != request.user.pk and request.user.role != User.Role.ADMIN:
        raise Http404
    note.delete()
    messages.success(request, "Note deleted.")
    return redirect("dashboards:student", pk=pk)


@staff
@require_GET
def payments(request):
    month_start = _month_start()
    successful = Payment.objects.filter(status=Payment.Status.SUCCESSFUL)
    return render(
        request,
        "dashboards/payments.html",
        {
            "payments": Payment.objects.select_related("user").prefetch_related("refunds")[:100],
            "month_total": successful.filter(paid_at__gte=month_start).aggregate(total=Sum("amount"))["total"] or 0,
            "month_count": successful.filter(paid_at__gte=month_start).count(),
            "refunds_waiting": Refund.objects.filter(status=Refund.Status.REQUESTED).select_related("payment"),
        },
    )
