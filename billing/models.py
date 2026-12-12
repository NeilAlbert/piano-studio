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


class Payment(models.Model):
    """One online payment attempt. Exactly one of booking / series / package_purchase is what it pays for."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SUCCESSFUL = "successful", "Successful"
        FAILED = "failed", "Failed"
        ABANDONED = "abandoned", "Abandoned"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="payments")
    booking = models.ForeignKey(
        "bookings.Booking", null=True, blank=True, on_delete=models.SET_NULL, related_name="payments"
    )
    series = models.ForeignKey(
        "bookings.BookingSeries", null=True, blank=True, on_delete=models.SET_NULL, related_name="payments"
    )
    package_purchase = models.ForeignKey(
        PackagePurchase, null=True, blank=True, on_delete=models.SET_NULL, related_name="payments"
    )
    provider = models.CharField(max_length=30, default="paystack")
    reference = models.CharField(max_length=64, unique=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    description = models.CharField(max_length=255)
    authorization_url = models.URLField(max_length=500, blank=True)
    gateway_id = models.CharField(max_length=64, blank=True, help_text="Paystack transaction id")
    channel = models.CharField(max_length=40, blank=True, help_text="card, mobile_money, bank_transfer…")
    paid_at = models.DateTimeField(null=True, blank=True)
    problem = models.CharField(max_length=255, blank=True, help_text="Why verification failed, if it did.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="payment_amount_positive"),
            models.CheckConstraint(
                condition=(
                    Q(booking__isnull=False, series__isnull=True, package_purchase__isnull=True)
                    | Q(booking__isnull=True, series__isnull=False, package_purchase__isnull=True)
                    | Q(booking__isnull=True, series__isnull=True, package_purchase__isnull=False)
                ),
                name="payment_pays_for_exactly_one_thing",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.reference} {self.amount} {self.currency} ({self.get_status_display()})"

    @property
    def amount_subunits(self) -> int:
        """Paystack amounts are in the smallest unit (pesewas)."""
        return int((self.amount * 100).to_integral_value())

    @property
    def refunded_amount(self):
        from django.db.models import Sum

        return self.refunds.exclude(status=Refund.Status.FAILED).aggregate(total=Sum("amount"))["total"] or 0


class Refund(models.Model):
    """Money going back to a payer. Created as a request; sent only when an admin approves it."""

    class Status(models.TextChoices):
        REQUESTED = "requested", "Waiting for admin"
        PROCESSING = "processing", "Sent to Paystack"
        PROCESSED = "processed", "Refunded"
        FAILED = "failed", "Failed"

    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="refunds")
    booking = models.ForeignKey(
        "bookings.Booking", null=True, blank=True, on_delete=models.SET_NULL, related_name="refunds"
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    reason = models.CharField(max_length=255)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.REQUESTED, db_index=True)
    gateway_id = models.CharField(max_length=64, blank=True, help_text="Paystack refund id")
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="refund_amount_positive"),
            # A cancelled lesson is refunded at most once.
            models.UniqueConstraint(
                fields=["booking"],
                condition=Q(booking__isnull=False) & ~Q(status="failed"),
                name="one_live_refund_per_booking",
            ),
        ]

    def __str__(self) -> str:
        return f"Refund {self.amount} on {self.payment.reference} ({self.get_status_display()})"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.payment_id is None or self.amount is None:
            return
        if self.payment.status != Payment.Status.SUCCESSFUL:
            raise ValidationError("Only successful payments can be refunded.")
        already = self.payment.refunds.exclude(status=self.Status.FAILED).exclude(pk=self.pk)
        left = self.payment.amount - sum(r.amount for r in already)
        if self.amount > left:
            raise ValidationError({"amount": f"At most {left} can still be refunded on this payment."})
