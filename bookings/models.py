from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class BookingQuerySet(models.QuerySet):
    def holding_time(self, now=None):
        """Bookings that occupy the instructor's time: confirmed, or pending with an unexpired payment hold."""
        now = now or timezone.now()
        return self.filter(
            Q(status=Booking.Status.CONFIRMED)
            | Q(status=Booking.Status.PENDING) & (Q(hold_expires_at__isnull=True) | Q(hold_expires_at__gt=now))
        )

    def upcoming(self, now=None):
        return self.holding_time(now).filter(start_at__gte=now or timezone.now()).order_by("start_at")


class BookingSeries(models.Model):
    """A weekly run of lessons booked together."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CANCELLED = "cancelled", "Cancelled"

    student = models.ForeignKey("students.Student", on_delete=models.CASCADE, related_name="booking_series")
    instructor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    lesson_type = models.ForeignKey("catalog.LessonType", on_delete=models.PROTECT, related_name="+")
    start_date = models.DateField()
    weeks = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    booked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "booking series"

    def __str__(self) -> str:
        return f"{self.weeks} weekly lessons for {self.student} from {self.start_date}"


class Booking(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting payment"
        CONFIRMED = "confirmed", "Confirmed"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"
        NO_SHOW = "no_show", "No-show"

    class PaymentStatus(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PENDING = "pending", "Payment in progress"
        PAID = "paid", "Paid"
        REFUNDED = "refunded", "Refunded"
        FAILED = "failed", "Failed"

    class PaymentMethod(models.TextChoices):
        PAYSTACK = "paystack", "Online (Paystack)"
        PACKAGE_CREDIT = "package_credit", "Package credit"
        AT_STUDIO = "at_studio", "Pay at the studio"

    # Statuses that block the instructor's time in the database (see migration 0002).
    BLOCKING = (Status.PENDING, Status.CONFIRMED)
    OPEN = (Status.PENDING, Status.CONFIRMED)  # can still be cancelled or moved

    student = models.ForeignKey("students.Student", on_delete=models.PROTECT, related_name="bookings")
    instructor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="teaching")
    lesson_type = models.ForeignKey("catalog.LessonType", on_delete=models.PROTECT, related_name="bookings")
    series = models.ForeignKey(BookingSeries, null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings")
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)

    payment_method = models.CharField(max_length=20, choices=PaymentMethod.choices)
    payment_status = models.CharField(max_length=20, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID)
    amount = models.DecimalField(max_digits=10, decimal_places=2, help_text="Lesson price when it was booked.")
    currency = models.CharField(max_length=3, default="GHS")
    package_purchase = models.ForeignKey(
        "billing.PackagePurchase", null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings"
    )
    hold_expires_at = models.DateTimeField(
        null=True, blank=True, help_text="Unpaid online bookings release the time slot after this."
    )

    booked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    student_notes = models.CharField(max_length=500, blank=True)
    reschedule_count = models.PositiveSmallIntegerField(default=0)
    rescheduled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.CharField(max_length=500, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = BookingQuerySet.as_manager()

    class Meta:
        ordering = ["start_at"]
        indexes = [
            models.Index(fields=["instructor", "start_at"]),
            models.Index(fields=["student", "start_at"]),
            models.Index(fields=["status", "start_at"]),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(end_at__gt=models.F("start_at")), name="booking_end_after_start"),
            models.CheckConstraint(
                condition=~Q(payment_method="package_credit") | Q(package_purchase__isnull=False),
                name="credit_booking_has_package",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.lesson_type.name} for {self.student} at {self.start_at:%Y-%m-%d %H:%M}"

    @property
    def is_open(self) -> bool:
        return self.status in self.OPEN

    @property
    def duration_minutes(self) -> int:
        return int((self.end_at - self.start_at).total_seconds() // 60)

    @property
    def is_trial(self) -> bool:
        return self.lesson_type.is_trial
