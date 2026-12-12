from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class SiteSettings(models.Model):
    """Single row of studio-wide settings, edited in the admin (replaces PHP `system_settings`)."""

    # Money & booking policy
    currency_code = models.CharField(max_length=3, default="GHS")
    currency_symbol = models.CharField(max_length=8, default="GH₵")
    cancellation_policy_hours = models.PositiveSmallIntegerField(default=24)
    booking_horizon_days = models.PositiveSmallIntegerField(default=60)
    max_series_weeks = models.PositiveSmallIntegerField(default=16)
    min_notice_hours = models.PositiveSmallIntegerField(
        default=2, help_text="How far ahead a lesson must be booked. 0 allows any future time."
    )
    reminder_hours = models.PositiveSmallIntegerField(
        default=24, help_text="Email a reminder this many hours before each lesson. 0 turns reminders off."
    )
    payment_hold_minutes = models.PositiveSmallIntegerField(
        default=30, help_text="How long an unpaid online booking holds its time slot before it is released."
    )
    slot_step_minutes = models.PositiveSmallIntegerField(
        default=30, help_text="Spacing of the start times offered to students, e.g. 30 → 16:00, 16:30, 17:00."
    )

    # Contact
    contact_email = models.EmailField(default="hello@pianostudio.example")
    contact_phone = models.CharField(max_length=30, blank=True)
    address = models.CharField(max_length=255, blank=True)
    hours = models.CharField(max_length=255, blank=True)
    instagram_url = models.URLField(blank=True)
    youtube_url = models.URLField(blank=True)
    whatsapp_number = models.CharField(max_length=30, blank=True, help_text="International format, e.g. +233550000000")

    # Instructor profile (About page)
    instructor_name = models.CharField(max_length=120, default="Ama Mensah")
    instructor_title = models.CharField(max_length=120, default="Founder & Lead Instructor")
    instructor_location = models.CharField(max_length=120, default="Accra, Ghana")
    tagline = models.CharField(max_length=255, default="Patient, structured piano lessons for every age and level.")
    bio = models.TextField(blank=True)
    philosophy = models.TextField(blank=True)
    approach = models.TextField(blank=True)
    credentials = models.TextField(blank=True, help_text="One item per line.")
    experience = models.TextField(blank=True, help_text="One item per line.")

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "site settings"
        verbose_name_plural = "site settings"

    def __str__(self) -> str:
        return "Site settings"

    def save(self, *args, **kwargs):
        self.pk = 1  # always the single row
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):  # the settings row can't be deleted
        return 0, {}

    @classmethod
    def load(cls) -> "SiteSettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @staticmethod
    def _lines(text: str) -> list[str]:
        return [line.strip() for line in text.splitlines() if line.strip()]

    @property
    def credential_list(self) -> list[str]:
        return self._lines(self.credentials)

    @property
    def experience_list(self) -> list[str]:
        return self._lines(self.experience)

    @property
    def instructor_first_name(self) -> str:
        return self.instructor_name.split(" ")[0] if self.instructor_name else ""

    @property
    def whatsapp_digits(self) -> str:
        return "".join(ch for ch in self.whatsapp_number if ch.isdigit())


class PublishedQuerySet(models.QuerySet):
    def published(self):
        return self.filter(status=Testimonial.Status.PUBLISHED)


class Testimonial(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending review"
        PUBLISHED = "published", "Published"
        HIDDEN = "hidden", "Hidden"

    student_name = models.CharField(max_length=80)
    designation = models.CharField(max_length=120, blank=True, help_text="e.g. “Parent of a 7-year-old”")
    testimonial = models.TextField()
    rating = models.PositiveSmallIntegerField(default=5, validators=[MinValueValidator(1), MaxValueValidator(5)])
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    sort_order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = PublishedQuerySet.as_manager()

    class Meta:
        ordering = ["sort_order", "-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(rating__gte=1, rating__lte=5), name="testimonial_rating_1_to_5"),
        ]

    def __str__(self) -> str:
        return f"{self.student_name} ({self.get_status_display()})"

    @property
    def empty_stars(self) -> int:
        return 5 - self.rating


class FAQ(models.Model):
    question = models.CharField(max_length=190)
    answer = models.TextField()
    display_order = models.IntegerField(default=0)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_order", "id"]
        verbose_name = "FAQ"
        verbose_name_plural = "FAQs"

    def __str__(self) -> str:
        return self.question


class ContactMessage(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "New"
        READ = "read", "Read"
        REPLIED = "replied", "Replied"
        SPAM = "spam", "Spam"

    name = models.CharField(max_length=120)
    email = models.EmailField(max_length=190)
    phone = models.CharField(max_length=25, blank=True)
    subject = models.CharField(max_length=190)
    message = models.TextField(max_length=5000)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW, db_index=True)
    ip_hash = models.CharField(
        max_length=64, blank=True, help_text="Keyed hash of the sender's IP; the IP itself is not stored."
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.subject} — {self.name}"
