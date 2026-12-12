"""Who may act for which student. Every booking path checks these server-side."""

from django.db.models import Q, QuerySet

from accounts.models import User

from .models import Student

STAFF_ROLES = (User.Role.INSTRUCTOR, User.Role.ADMIN)


def is_staff_role(user: User) -> bool:
    return user.is_authenticated and user.role in STAFF_ROLES


def manageable_students(user: User) -> QuerySet[Student]:
    """Students this user may book for: themselves and their children; staff may book for anyone."""
    if not user.is_authenticated:
        return Student.objects.none()
    active = Student.objects.filter(is_active=True)
    if is_staff_role(user):
        return active
    return active.filter(Q(user=user) | Q(parents=user)).distinct()


def can_manage_student(user: User, student: Student) -> bool:
    return manageable_students(user).filter(pk=student.pk).exists()


def own_student_profile(user: User) -> Student | None:
    """An adult student's own profile, created on first use from their account name."""
    if user.role != User.Role.STUDENT:
        return getattr(user, "student_profile", None)
    student, _ = Student.objects.get_or_create(
        user=user, defaults={"first_name": user.first_name or user.email.split("@")[0], "last_name": user.last_name}
    )
    return student
