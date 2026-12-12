from django.conf import settings
from django.db import models
from django.db.models import Q


class PackagePurchase(models.Model):
    """A bought bundle of lesson credits. ``credits_remaining`` is a cached balance; the ledger is the history."""

    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting payment"
        ACTIVE = "active", "Active"
        COMPLETED = "completed", "Used up"
        EXPIRED = "expired", "Expired"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="package_purchases")
    package = models.ForeignKey("catalog.Package", on_delete=models.PROTECT, related_name="purchases")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    credits_remaining = models.IntegerField(default=0)
    activated_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(credits_remaining__gte=0), name="purchase_credits_not_negative")
        ]

    def __str__(self) -> str:
        return f"{self.package} for {self.user} ({self.credits_remaining} left)"

    @property
    def lesson_type(self):
        return self.package.lesson_type


class CreditLedgerEntry(models.Model):
    class Reason(models.TextChoices):
        PURCHASE = "purchase", "Package activated"
        REDEEMED = "lesson_redeemed", "Used for a lesson"
        RETURNED = "lesson_returned", "Returned (lesson cancelled)"
        EXPIRY = "expiry", "Expired"
        ADJUSTMENT = "adjustment", "Manual adjustment"

    purchase = models.ForeignKey(PackagePurchase, on_delete=models.CASCADE, related_name="ledger")
    booking = models.ForeignKey(
        "bookings.Booking", null=True, blank=True, on_delete=models.SET_NULL, related_name="credit_entries"
    )
    change = models.IntegerField()
    reason = models.CharField(max_length=30, choices=Reason.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name_plural = "credit ledger entries"
        constraints = [
            # A lesson can use a credit once and give it back once: makes redeem/return safe to retry.
            models.UniqueConstraint(
                fields=["booking", "reason"],
                condition=Q(booking__isnull=False),
                name="one_ledger_entry_per_booking_and_reason",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.change:+d} {self.get_reason_display()}"
