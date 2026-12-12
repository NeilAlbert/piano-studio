from django.conf import settings
from django.db import models


class Student(models.Model):
    """A person who takes lessons. Adults have their own login (``user``); children are managed by parents."""

    class Level(models.TextChoices):
        BEGINNER = "beginner", "Beginner"
        INTERMEDIATE = "intermediate", "Intermediate"
        ADVANCED = "advanced", "Advanced"

    class Format(models.TextChoices):
        EITHER = "either", "Online or in person"
        ONLINE = "online", "Online"
        IN_PERSON = "in_person", "In person"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="student_profile",
        help_text="The student's own login, if they have one. Children usually don't.",
    )
    parents = models.ManyToManyField(settings.AUTH_USER_MODEL, through="ParentStudent", related_name="children")
    first_name = models.CharField(max_length=80)
    last_name = models.CharField(max_length=80)
    date_of_birth = models.DateField(null=True, blank=True)
    skill_level = models.CharField(max_length=20, choices=Level.choices, default=Level.BEGINNER)
    preferred_format = models.CharField(max_length=20, choices=Format.choices, default=Format.EITHER)
    learning_goals = models.CharField(max_length=500, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["first_name", "last_name"]

    def __str__(self) -> str:
        return self.full_name

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class ParentStudent(models.Model):
    parent = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="parent_links")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="parent_links")
    relationship = models.CharField(max_length=30, default="guardian")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["parent", "student"], name="unique_parent_student")]

    def __str__(self) -> str:
        return f"{self.parent} → {self.student} ({self.relationship})"


class InstructorNote(models.Model):
    """Private notes the instructor keeps about a student. Never shown to students or parents."""

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="instructor_notes")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    note = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Note on {self.student} ({self.created_at:%Y-%m-%d})"
