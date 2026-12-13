"""Admin-site access by role.

- Admin role: superuser (everything, including sending refunds).
- Instructor role: staff with the "Instructors" group: manage lessons, prices, packages,
  availability, students, notes and site content; look at (not change) payments and
  refunds. Money-moving actions are admin-only.
- Student / parent: no admin access.
"""

from django.contrib.auth.models import Group, Permission

INSTRUCTOR_GROUP = "Instructors"

INSTRUCTOR_PERMISSIONS = {
    "catalog": {"program": "acv", "lessontype": "acv", "package": "acv"},
    "content": {"sitesettings": "cv", "testimonial": "acdv", "faq": "acdv", "contactmessage": "cv"},
    "scheduling": {"availabilityrule": "acdv", "availabilityexception": "acdv"},
    "students": {"student": "acv", "parentstudent": "acdv", "instructornote": "acdv"},
    "bookings": {"booking": "cv", "bookingseries": "v"},
    "billing": {"packagepurchase": "v", "payment": "v", "refund": "v", "creditledgerentry": "v"},
    "notifications": {"notification": "v"},
    "accounts": {"user": "v", "profile": "v"},
}
_ACTIONS = {"a": "add", "c": "change", "d": "delete", "v": "view"}


def sync_instructor_group(**kwargs) -> Group:
    """Create/refresh the Instructors group. Runs after every migrate."""
    group, _ = Group.objects.get_or_create(name=INSTRUCTOR_GROUP)
    wanted = []
    for app_label, models in INSTRUCTOR_PERMISSIONS.items():
        for model, letters in models.items():
            codenames = [f"{_ACTIONS[letter]}_{model}" for letter in letters]
            wanted += list(Permission.objects.filter(content_type__app_label=app_label, codename__in=codenames))
    group.permissions.set(wanted)
    return group


def apply_role(user) -> None:
    """Keep group membership in step with the role (called after the user is saved)."""
    from .models import User

    group = Group.objects.filter(name=INSTRUCTOR_GROUP).first() or sync_instructor_group()
    if user.role == User.Role.INSTRUCTOR:
        user.groups.add(group)
    else:
        user.groups.remove(group)
