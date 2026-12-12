from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class Weekday(models.IntegerChoices):
    """Python's convention (Monday = 0). The PHP site used Sunday = 0; the importer converts."""

    MONDAY = 0, "Monday"
    TUESDAY = 1, "Tuesday"
    WEDNESDAY = 2, "Wednesday"
    THURSDAY = 3, "Thursday"
    FRIDAY = 4, "Friday"
    SATURDAY = 5, "Saturday"
    SUNDAY = 6, "Sunday"


class AvailabilityRule(models.Model):
    """A weekly window the instructor teaches in, in studio-local wall-clock time."""

    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="availability_rules"
    )
    day_of_week = models.PositiveSmallIntegerField(choices=Weekday.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()
    active = models.BooleanField(default=True, help_text="Untick to pause this window without deleting it.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["day_of_week", "start_time"]
        indexes = [models.Index(fields=["instructor", "day_of_week"])]
        constraints = [
            models.CheckConstraint(condition=Q(end_time__gt=models.F("start_time")), name="rule_end_after_start"),
            models.CheckConstraint(condition=Q(day_of_week__lte=6), name="rule_valid_weekday"),
        ]

    def __str__(self) -> str:
        return f"{self.get_day_of_week_display()} {self.start_time:%H:%M}–{self.end_time:%H:%M}"

    def clean(self):
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError({"end_time": "End time must be after start time."})


class AvailabilityException(models.Model):
    """A one-off change for a single date: block time off, or add extra hours."""

    class Type(models.TextChoices):
        BLOCKED = "blocked", "Blocked (no bookings)"
        EXTRA = "custom_available", "Extra hours"

    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="availability_exceptions"
    )
    date = models.DateField()
    type = models.CharField(max_length=20, choices=Type.choices, default=Type.BLOCKED)
    start_time = models.TimeField(null=True, blank=True, help_text="Leave both times empty to block the whole day.")
    end_time = models.TimeField(null=True, blank=True)
    reason = models.CharField(max_length=255, blank=True, help_text="Private note, never shown to students.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "start_time"]
        indexes = [models.Index(fields=["instructor", "date"])]
        constraints = [
            # Either a whole-day block (no times) or a proper time range.
            models.CheckConstraint(
                condition=(
                    Q(type="blocked", start_time__isnull=True, end_time__isnull=True)
                    | Q(start_time__isnull=False, end_time__isnull=False, end_time__gt=models.F("start_time"))
                ),
                name="exception_times_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.date:%Y-%m-%d} {self.get_type_display()} ({self.hours_label})"

    @property
    def is_full_day(self) -> bool:
        return self.start_time is None

    @property
    def hours_label(self) -> str:
        if self.is_full_day:
            return "Whole day"
        return f"{self.start_time:%H:%M}–{self.end_time:%H:%M}"

    def clean(self):
        has_start, has_end = self.start_time is not None, self.end_time is not None
        if has_start != has_end:
            raise ValidationError("Give both a start and an end time, or neither for a whole-day block.")
        if self.type == self.Type.EXTRA and not has_start:
            raise ValidationError({"start_time": "Extra hours need a start and end time."})
        if has_start and self.end_time <= self.start_time:
            raise ValidationError({"end_time": "End time must be after start time."})
