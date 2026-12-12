"""Online payments with Paystack.

Flow: create a Payment at the database price -> Paystack checkout -> the payer comes back
(callback) and/or Paystack calls us (webhook) -> we ask Paystack's API what happened
(never trusting the browser or the webhook body) -> amount and currency must match ->
fulfil inside a transaction, exactly once: confirm the lesson(s) or activate the package.

Money only goes back out when an admin sends a refund; cancelled paid lessons create a
refund *request* for the admin to approve.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from accounts.models import User
from catalog.models import Package
from content.models import SiteSettings
from notifications import events

from . import credits, paystack
from .models import PackagePurchase, Payment, Refund

logger = logging.getLogger(__name__)

UNAVAILABLE = "Online payment isn't available right now. Please try again later or contact the studio."


class PaymentError(Exception):
    """A payment problem with a message that is safe to show to the user."""


def _reference(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(8).upper()}"


def _launch(payment: Payment, user: User, callback_url: str, metadata: dict) -> Payment:
    """Open the Paystack checkout for a saved Payment. Runs outside any transaction (network call)."""
    try:
        data = paystack.initialize(
            email=user.email,
            amount_subunits=payment.amount_subunits,
            currency=payment.currency,
            reference=payment.reference,
            callback_url=callback_url,
            metadata={"payment_id": payment.pk, **metadata},
        )
    except paystack.PaystackError as exc:
        logger.error("paystack initialize failed: %s", exc, extra={"payment_id": payment.pk})
        Payment.objects.filter(pk=payment.pk).update(status=Payment.Status.FAILED, problem="Checkout could not start")
        raise PaymentError(UNAVAILABLE) from exc
    url = data.get("authorization_url", "")
    if not url.startswith("https://"):
        Payment.objects.filter(pk=payment.pk).update(status=Payment.Status.FAILED, problem="No checkout URL")
        raise PaymentError(UNAVAILABLE)
    payment.authorization_url = url
    payment.save(update_fields=["authorization_url", "updated_at"])
    return payment


def booking_targets(booking):
    """What paying for ``booking`` covers: the lesson, or every unpaid pending lesson of its weekly series."""
    from bookings.models import Booking

    unpaid = (Booking.PaymentStatus.UNPAID, Booking.PaymentStatus.PENDING, Booking.PaymentStatus.FAILED)
    if booking.series_id:
        lessons = list(
            booking.series.bookings.filter(
                status=Booking.Status.PENDING, payment_method=Booking.PaymentMethod.PAYSTACK, payment_status__in=unpaid
            ).order_by("start_at")
        )
        if len(lessons) > 1:
            return lessons, booking.series
    return [booking], None


def start_booking_checkout(*, user: User, booking, callback_url: str, now: datetime | None = None) -> Payment:
    from bookings.models import Booking
    from bookings.services import can_view

    now = now or timezone.now()
    if not paystack.is_configured():
        raise PaymentError(UNAVAILABLE)
    if not can_view(user, booking):
        raise PaymentError("You can't pay for this lesson.")
    if booking.payment_method != Booking.PaymentMethod.PAYSTACK or booking.status != Booking.Status.PENDING:
        raise PaymentError("This lesson doesn't need paying online.")

    site = SiteSettings.load()
    with transaction.atomic():
        lessons, series = booking_targets(booking)
        lessons = list(Booking.objects.select_for_update().filter(pk__in=[b.pk for b in lessons]).order_by("start_at"))
        if any(b.status != Booking.Status.PENDING for b in lessons):
            raise PaymentError("This lesson doesn't need paying online.")
        if any(b.hold_expires_at and b.hold_expires_at <= now for b in lessons):
            raise PaymentError("The time we held for you has run out. Please book again.")
        # Give the payer a fresh window to finish checkout.
        Booking.objects.filter(pk__in=[b.pk for b in lessons]).update(
            hold_expires_at=now + timedelta(minutes=site.payment_hold_minutes),
            payment_status=Booking.PaymentStatus.PENDING,
            updated_at=now,
        )
        total = sum(b.amount for b in lessons)
        first = lessons[0]
        description = (
            f"{len(lessons)} weekly {first.lesson_type.name} lessons for {first.student.full_name}"
            if series
            else f"{first.lesson_type.name} for {first.student.full_name}, "
            f"{timezone.localtime(first.start_at):%d %b %Y %H:%M}"
        )
        payment = Payment.objects.create(
            user=user,
            booking=None if series else first,
            series=series,
            reference=_reference("SR" if series else "BK"),
            amount=total,
            currency=first.currency,
            description=description[:255],
        )
    return _launch(payment, user, callback_url, {"booking_ids": [b.pk for b in lessons]})


def start_package_checkout(*, user: User, package: Package, callback_url: str) -> Payment:
    if not paystack.is_configured():
        raise PaymentError(UNAVAILABLE)
    if not package.active or not package.lesson_type.active:
        raise PaymentError("That package isn't available any more.")
    site = SiteSettings.load()
    with transaction.atomic():
        purchase = PackagePurchase.objects.create(user=user, package=package)
        payment = Payment.objects.create(
            user=user,
            package_purchase=purchase,
            reference=_reference("PK"),
            amount=package.price,
            currency=site.currency_code,
            description=f"{package.name} ({package.lesson_count} × {package.lesson_type.name})"[:255],
        )
    return _launch(payment, user, callback_url, {"package_purchase_id": purchase.pk})


def confirm(reference: str, now: datetime | None = None) -> Payment | None:
    """Check a payment with Paystack and fulfil it once. Safe to call any number of times.

    Returns the Payment (or None for an unknown reference). Raises PaystackError if
    Paystack can't be reached, so a webhook can answer 500 and be retried.
    """
    now = now or timezone.now()
    payment = Payment.objects.filter(reference=reference).first()
    if payment is None:
        logger.warning("payment with unknown reference")
        return None
    if payment.status == Payment.Status.SUCCESSFUL:
        return payment

    data = paystack.verify(reference)
    result = data.get("status", "")
    if result in ("failed", "abandoned"):
        Payment.objects.filter(pk=payment.pk, status=Payment.Status.PENDING).update(status=result, updated_at=now)
        _mark_lessons(payment, "failed")
        payment.refresh_from_db()
        return payment
    if result != "success":
        return payment  # still in progress

    if (
        int(data.get("amount", -1)) != payment.amount_subunits
        or str(data.get("currency", "")).upper() != payment.currency
    ):
        logger.error(
            "payment amount/currency mismatch",
            extra={"reference": reference, "expected": payment.amount_subunits, "got": data.get("amount")},
        )
        Payment.objects.filter(pk=payment.pk).exclude(status=Payment.Status.SUCCESSFUL).update(
            status=Payment.Status.FAILED, problem="Amount or currency did not match the order", updated_at=now
        )
        payment.refresh_from_db()
        return payment

    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment.pk)
        if payment.status == Payment.Status.SUCCESSFUL:
            return payment  # someone else fulfilled it while we were asking Paystack
        payment.status = Payment.Status.SUCCESSFUL
        payment.paid_at = now
        payment.gateway_id = str(data.get("id", ""))[:64]
        payment.channel = str(data.get("channel", ""))[:40]
        payment.problem = ""
        payment.save()
        _fulfil(payment, now)
        events.payment_received(payment)
    logger.info("payment confirmed", extra={"payment_id": payment.pk})
    return payment


def _lessons_paid_by(payment: Payment):
    from bookings.models import Booking

    if payment.booking_id:
        return Booking.objects.filter(pk=payment.booking_id)
    if payment.series_id:
        return Booking.objects.filter(
            series_id=payment.series_id, payment_method=Booking.PaymentMethod.PAYSTACK
        ).exclude(payment_status__in=(Booking.PaymentStatus.PAID, Booking.PaymentStatus.REFUNDED))
    return Booking.objects.none()


def _mark_lessons(payment: Payment, payment_status: str) -> None:
    from bookings.models import Booking

    _lessons_paid_by(payment).filter(status=Booking.Status.PENDING).update(payment_status=payment_status)


def _fulfil(payment: Payment, now: datetime) -> None:
    """Inside the payment's transaction: hand over what was paid for."""
    from bookings.models import Booking
    from bookings.services import release_expired_holds
    from scheduling.slots import is_slot_free

    if payment.package_purchase_id:
        credits.activate(payment.package_purchase, now)
        return

    # Lock order matches booking changes (instructor first, then lessons) to avoid deadlocks.
    lessons = _lessons_paid_by(payment)
    confirmed = []
    instructor_ids = set(lessons.values_list("instructor_id", flat=True))
    list(User.objects.select_for_update().filter(pk__in=instructor_ids).order_by("pk"))
    for lesson in lessons.select_for_update().select_related("instructor"):
        if lesson.status == Booking.Status.PENDING:
            lesson.status = Booking.Status.CONFIRMED
            lesson.payment_status = Booking.PaymentStatus.PAID
            lesson.hold_expires_at = None
            lesson.save()
            confirmed.append(lesson)
            continue
        released = lesson.status == Booking.Status.CANCELLED and lesson.cancelled_by_id is None
        if released:
            # The hold ran out before Paystack told us. Keep the lesson if its time is still free.
            release_expired_holds(lesson.instructor, now)
            if is_slot_free(
                lesson.instructor, lesson.start_at, lesson.duration_minutes, now=now, exclude_booking_id=lesson.pk
            ):
                lesson.status = Booking.Status.CONFIRMED
                lesson.payment_status = Booking.PaymentStatus.PAID
                lesson.cancelled_at = None
                lesson.cancellation_reason = ""
                lesson.hold_expires_at = None
                lesson.save()
                confirmed.append(lesson)
                continue
        lesson.payment_status = Booking.PaymentStatus.PAID
        lesson.save(update_fields=["payment_status", "updated_at"])
        reason = (
            "Time slot was released before payment completed"
            if released
            else "Lesson was cancelled before payment completed"
            if lesson.status == Booking.Status.CANCELLED
            else "Lesson was already paid"
        )
        _refund_request(payment, lesson, lesson.amount, reason, actor=None)
    events.lessons_confirmed(confirmed)


def _refund_request(payment: Payment, booking, amount, reason: str, actor) -> Refund:
    existing = Refund.objects.filter(booking=booking).exclude(status=Refund.Status.FAILED).first()
    if existing:
        return existing
    refund = Refund.objects.create(
        payment=payment, booking=booking, amount=amount, reason=reason[:255], created_by=actor
    )
    events.refund_requested(refund)
    logger.info("refund requested", extra={"refund_id": refund.pk, "reason": reason})
    return refund


def request_refund_for_cancelled(booking, actor) -> Refund | None:
    """A paid online lesson was cancelled: queue its refund for the admin to approve."""
    from bookings.models import Booking

    if booking.payment_method != Booking.PaymentMethod.PAYSTACK or booking.payment_status != Booking.PaymentStatus.PAID:
        return None
    payment = (
        Payment.objects.filter(status=Payment.Status.SUCCESSFUL)
        .filter(_payment_covering(booking))
        .order_by("-paid_at")
        .first()
    )
    if payment is None:
        logger.error("paid booking has no successful payment", extra={"booking_id": booking.pk})
        return None
    return _refund_request(payment, booking, booking.amount, "Lesson cancelled", actor)


def _payment_covering(booking):
    from django.db.models import Q

    q = Q(booking=booking)
    if booking.series_id:
        q |= Q(series_id=booking.series_id)
    return q


def send_refund(refund: Refund, actor: User, now: datetime | None = None) -> Refund:
    """Admin approved: ask Paystack to return the money."""
    now = now or timezone.now()
    if refund.status != Refund.Status.REQUESTED:
        raise PaymentError("Only refunds waiting for approval can be sent.")
    try:
        data = paystack.refund(
            transaction_reference=refund.payment.reference,
            amount_subunits=int((refund.amount * 100).to_integral_value()),
            reason=refund.reason,
        )
    except paystack.PaystackError as exc:
        logger.error("paystack refund failed: %s", exc, extra={"refund_id": refund.pk})
        refund.note = "Paystack refused the refund; see logs. You can retry or refund by hand."
        refund.save(update_fields=["note"])
        raise PaymentError("Paystack didn't accept the refund. Try again, or refund by hand and mark it done.") from exc
    refund.status = Refund.Status.PROCESSING
    refund.gateway_id = str(data.get("id", ""))[:64]
    refund.note = f"Sent by {actor.email}"
    refund.save(update_fields=["status", "gateway_id", "note"])
    return refund


def complete_refund(refund: Refund, now: datetime | None = None, note: str = "") -> Refund:
    from bookings.models import Booking

    now = now or timezone.now()
    with transaction.atomic():
        refund = Refund.objects.select_for_update().get(pk=refund.pk)
        if refund.status == Refund.Status.PROCESSED:
            return refund
        refund.status = Refund.Status.PROCESSED
        refund.processed_at = now
        if note:
            refund.note = note[:255]
        refund.save()
        if refund.booking_id:
            Booking.objects.filter(pk=refund.booking_id).update(payment_status=Booking.PaymentStatus.REFUNDED)
        events.refund_processed(refund)
    return refund


def handle_refund_event(event: str, data: dict) -> None:
    """Paystack webhook refund.processed / refund.failed."""
    gateway_id = str(data.get("id", ""))
    reference = str(data.get("transaction_reference", ""))
    refunds = Refund.objects.filter(status=Refund.Status.PROCESSING)
    refund = (refunds.filter(gateway_id=gateway_id).first() if gateway_id else None) or (
        refunds.filter(payment__reference=reference).order_by("created_at").first() if reference else None
    )
    if refund is None:
        logger.warning("refund webhook for unknown refund", extra={"event": event})
        return
    if event == "refund.processed":
        complete_refund(refund)
    elif event == "refund.failed":
        Refund.objects.filter(pk=refund.pk).update(
            status=Refund.Status.FAILED, note="Paystack reported the refund failed"
        )
