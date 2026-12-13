from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from .forms import ProfileForm
from .models import User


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


@login_required
@require_http_methods(["GET", "POST"])
def profile(request):
    form = ProfileForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profile saved.")
        return redirect("accounts:profile")
    return render(request, "accounts/profile.html", {"form": form})
