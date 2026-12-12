from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from .forms import ProfileForm
from .models import User
from .permissions import role_required


@login_required
@require_GET
def dashboard(request):
    """Send each role to its own home after login."""
    role = request.user.role
    if role == User.Role.ADMIN:
        return redirect("admin:index")
    if role == User.Role.INSTRUCTOR:
        return redirect("accounts:instructor_home")
    return redirect("accounts:member_home")


@role_required(User.Role.STUDENT, User.Role.PARENT)
@require_GET
def member_home(request):
    from bookings.models import Booking
    from students.access import manageable_students

    upcoming = Booking.objects.filter(student__in=manageable_students(request.user)).upcoming(timezone.now())
    return render(
        request,
        "accounts/dashboard.html",
        {"area": "Student & parent", "upcoming": upcoming.select_related("lesson_type", "student")[:5]},
    )


@role_required(User.Role.INSTRUCTOR)
@require_GET
def instructor_home(request):
    from bookings.models import Booking

    upcoming = Booking.objects.filter(instructor=request.user).upcoming(timezone.now())
    return render(
        request,
        "accounts/dashboard.html",
        {"area": "Instructor", "upcoming": upcoming.select_related("lesson_type", "student")[:5]},
    )


@login_required
@require_http_methods(["GET", "POST"])
def profile(request):
    form = ProfileForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile saved.")
        return redirect("accounts:profile")
    return render(request, "accounts/profile.html", {"form": form})
