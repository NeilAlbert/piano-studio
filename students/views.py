from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from accounts.models import User
from accounts.permissions import role_required

from .access import manageable_students, own_student_profile
from .forms import StudentForm
from .models import ParentStudent, Student

members = role_required(User.Role.STUDENT, User.Role.PARENT)


@members
@require_http_methods(["GET", "POST"])
def student_list(request):
    """Parents manage their children here; adult students see and edit their own profile."""
    if request.user.role == User.Role.STUDENT:
        own_student_profile(request.user)
    form = StudentForm(request.POST or None)
    if request.method == "POST":
        if request.user.role != User.Role.PARENT:
            raise Http404
        if form.is_valid():
            with transaction.atomic():
                child = form.save()
                ParentStudent.objects.create(parent=request.user, student=child)
            messages.success(request, f"{child.full_name} added. You can now book lessons for them.")
            return redirect("students:list")
    students = manageable_students(request.user)
    return render(
        request,
        "students/list.html",
        {"students": students, "form": form},
        status=400 if form.is_bound and not form.is_valid() else 200,
    )


@members
@require_http_methods(["GET", "POST"])
def student_edit(request, pk):
    try:
        student = manageable_students(request.user).get(pk=pk)
    except Student.DoesNotExist as exc:
        raise Http404 from exc
    form = StudentForm(request.POST or None, instance=student)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Details saved.")
        return redirect("students:list")
    return render(request, "students/edit.html", {"student": student, "form": form})
