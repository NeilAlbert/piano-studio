"""Booking rules. Every way of creating or changing a lesson goes through here.

Guarantees, checked on the server inside one transaction:
- Only someone allowed to act for the student can book, cancel or move their lessons.
- Lesson type and price come from the database, never from the browser.
- The time must be free *right now*: the instructor's row is locked, expired payment
  holds are released, and availability is re-checked. On PostgreSQL the database also
  refuses overlapping lessons (bookings/db.py), so two people can't win the same slot.
- One trial lesson per student. Package credits must match the lesson type.
- Students and parents can cancel or move a lesson only up to the cancellation-policy
  deadline; the instructor and admin can at any time.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import User
from billing import credits
from billing.models import PackagePurchase
from catalog.models import LessonType
from content.models import SiteSettings
from notifications import events
from scheduling.slots import is_slot_free, studio_instructor, studio_tz
from students.access import can_manage_student, is_staff_role
from students.models import Student

from .db import OVERLAP_CONSTRAINT
from .models import Booking, BookingSeries

logger = logging.getLogger(__name__)

Method = Booking.PaymentMethod


class BookingError(Exception):
    """A booking problem with a message that is safe to show to the user."""


@dataclass
class SeriesConflict(BookingError):
    dates: list[date] = field(default_factory=list)

    def __str__(self) -> str:
        return "Some weeks in this series aren't free: " + ", ".join(f"{d:%a %d %b}" for d in self.dates)


TAKEN = "That time was just booked by someone else. Please choose another time."


def _check_student(user: User, student: Student) -> None:
    if not student.is_active or not can_manage_student(user, student):
        raise BookingError("You can't book lessons for this student.")


def _check_lesson_type(lesson_type: LessonType) -> None:
    if not lesson_type.active or not lesson_type.program.active:
        raise BookingError("That lesson type isn't available any more.")


def _check_trial(student: Student, lesson_type: LessonType, count: int = 1) -> None:
    if not lesson_type.is_trial:
        return
    if count > 1:
        raise BookingError("A trial lesson can't be booked as a weekly series.")
    already = (
        Booking.objects.filter(student=student, lesson_type__is_trial=True)
        .exclude(status=Booking.Status.CANCELLED)
        .exists()
    )
    if already:
        raise BookingError(f"{student.first_name} has already had a trial lesson.")


def _check_method(user: User, method: str, purchase: PackagePurchase | None, lesson_type, needed: int, now) -> None:
    if method not in Method.values:
        raise BookingError("Choose how you'd like to pay.")
    if method == Method.AT_STUDIO and not is_staff_role(user):
        raise BookingError("Choose how you'd like to pay.")
    if method == Method.PACKAGE_CREDIT:
        usable = credits.usable_purchases(user, lesson_type, now)
        if purchase is None or not usable.filter(pk=purchase.pk).exists():
            raise BookingError("Choose one of your packages that covers this lesson type.")
        remaining = usable.get(pk=purchase.pk).credits_remaining
        if remaining < needed:
            raise BookingError(f"That package has {remaining} credit(s) left; this booking needs {needed}.")


def _lock(instructor: User) -> None:
    """Serialise bookings per instructor: concurrent requests queue here instead of racing."""
    User.objects.select_for_update().filter(pk=instructor.pk).first()


def release_expired_holds(instructor: User | None = None, now: datetime | None = None) -> int:
    """Cancel unpaid online bookings whose payment window has passed, freeing their slots."""
    now = now or timezone.now()
    expired = Booking.objects.filter(status=Booking.Status.PENDING, hold_expires_at__lte=now)
    if instructor is not None:
        expired = expired.filter(instructor=instructor)
    released = list(expired.select_related("student", "lesson_type"))
    if not released:
        return 0
    with transaction.atomic():
        count = Booking.objects.filter(
            pk__in=[b.pk for b in released], status=Booking.Status.PENDING, hold_expires_at__lte=now
        ).update(
            status=Booking.Status.CANCELLED,
            cancelled_at=now,
            cancellation_reason="Payment wasn't completed in time, so the slot was released.",
            updated_at=now,
        )
        for booking in released:
            events.booking_released(booking)
    logger.info("released %s expired booking holds", count)
    return count


def _create(*, user, student, lesson_type, instructor, start, method, purchase, notes, series, site, now) -> Booking:
    """Create one lesson. Caller holds the instructor lock inside a transaction."""
    if not is_slot_free(instructor, start, lesson_type.duration_minutes, now=now):
        raise BookingError("That time isn't available. Please choose another time.")
    is_credit = method == Method.PACKAGE_CREDIT
    is_online = method == Method.PAYSTACK
    booking = Booking.objects.create(
        student=student,
        instructor=instructor,
        lesson_type=lesson_type,
        series=series,
        start_at=start,
        end_at=start + timedelta(minutes=lesson_type.duration_minutes),
        status=Booking.Status.CONFIRMED if not is_online else Booking.Status.PENDING,
        payment_method=method,
        payment_status=Booking.PaymentStatus.PAID if is_credit else Booking.PaymentStatus.UNPAID,
        amount=lesson_type.price,
        currency=site.currency_code,
        package_purchase=purchase if is_credit else None,
        hold_expires_at=now + timedelta(minutes=site.payment_hold_minutes) if is_online else None,
        booked_by=user,
        student_notes=notes[:500],
    )
    if is_credit:
        try:
            credits.redeem(purchase.pk, booking, user, now)
        except credits.CreditError as exc:
            raise BookingError(str(exc)) from exc
    return booking


def _overlap_guard(exc: IntegrityError) -> BookingError:
    if OVERLAP_CONSTRAINT in str(exc):
        return BookingError(TAKEN)
    raise exc


def _aware(start: datetime) -> datetime:
    if timezone.is_naive(start):
        raise BookingError("Choose a time from the list.")
    return start.astimezone(studio_tz())


def book(
    *,
    user: User,
    student: Student,
    lesson_type: LessonType,
    start: datetime,
    method: str,
    purchase: PackagePurchase | None = None,
    notes: str = "",
    now: datetime | None = None,
) -> Booking:
    """Book one lesson. Raises BookingError with a user-safe message."""
    now = now or timezone.now()
    start = _aware(start)
    site = SiteSettings.load()
    _check_student(user, student)
    _check_lesson_type(lesson_type)
    _check_trial(student, lesson_type)
    _check_method(user, method, purchase, lesson_type, 1, now)
    instructor = studio_instructor()
    if instructor is None:
        raise BookingError("Booking is temporarily closed.")
    try:
        with transaction.atomic():
            _lock(instructor)
            release_expired_holds(instructor, now)
            booking = _create(
                user=user,
                student=student,
                lesson_type=lesson_type,
                instructor=instructor,
                start=start,
                method=method,
                purchase=purchase,
                notes=notes,
                series=None,
                site=site,
                now=now,
            )
            if booking.status == Booking.Status.CONFIRMED:
                events.lessons_confirmed([booking])
            else:
                events.lessons_reserved([booking])
    except IntegrityError as exc:
        raise _overlap_guard(exc) from exc
    logger.info("booking created", extra={"booking_id": booking.pk, "user_id": user.pk})
    return booking


def book_series(
    *,
    user: User,
    student: Student,
    lesson_type: LessonType,
    start: datetime,
    weeks: int,
    method: str,
    purchase: PackagePurchase | None = None,
    notes: str = "",
    now: datetime | None = None,
) -> BookingSeries:
    """Book the same time every week. All weeks are booked, or none (SeriesConflict lists the clashes)."""
    now = now or timezone.now()
    start = _aware(start)
    site = SiteSettings.load()
    if not 2 <= weeks <= site.max_series_weeks:
        raise BookingError(f"A weekly series can be 2 to {site.max_series_weeks} weeks long.")
    _check_student(user, student)
    _check_lesson_type(lesson_type)
    _check_trial(student, lesson_type, count=weeks)
    _check_method(user, method, purchase, lesson_type, weeks, now)
    instructor = studio_instructor()
    if instructor is None:
        raise BookingError("Booking is temporarily closed.")

    # Same wall-clock time each week (stays 16:00 across a daylight-saving change).
    local = start.replace(tzinfo=None)
    tz = studio_tz()
    starts = [(local + timedelta(weeks=i)).replace(tzinfo=tz) for i in range(weeks)]
    try:
        with transaction.atomic():
            _lock(instructor)
            release_expired_holds(instructor, now)
            clashes = [
                s.date() for s in starts if not is_slot_free(instructor, s, lesson_type.duration_minutes, now=now)
            ]
            if clashes:
                raise SeriesConflict(dates=clashes)
            series = BookingSeries.objects.create(
                student=student,
                instructor=instructor,
                lesson_type=lesson_type,
                start_date=start.date(),
                weeks=weeks,
                booked_by=user,
            )
            created = []
            for occurrence in starts:
                lesson = _create(
                    user=user,
                    student=student,
                    lesson_type=lesson_type,
                    instructor=instructor,
                    start=occurrence,
                    method=method,
                    purchase=purchase,
                    notes=notes,
                    series=series,
                    site=site,
                    now=now,
                )
                created.append(lesson)
            if created[0].status == Booking.Status.CONFIRMED:
                events.lessons_confirmed(created)
            else:
                events.lessons_reserved(created)
    except IntegrityError as exc:
        raise _overlap_guard(exc) from exc
    logger.info("booking series created", extra={"series_id": series.pk, "user_id": user.pk, "weeks": weeks})
    return series


def can_view(user: User, booking: Booking) -> bool:
    return is_staff_role(user) or can_manage_student(user, booking.student)


def change_deadline(booking: Booking, site: SiteSettings | None = None) -> datetime:
    site = site or SiteSettings.load()
    return booking.start_at - timedelta(hours=site.cancellation_policy_hours)


def can_change(user: User, booking: Booking, now: datetime | None = None) -> bool:
    """Whether ``user`` may still cancel or move this lesson themselves."""
    now = now or timezone.now()
    if not booking.is_open or not can_view(user, booking):
        return False
    return is_staff_role(user) or now <= change_deadline(booking)


def _check_change(user: User, booking: Booking, now: datetime, verb: str) -> None:
    if not can_view(user, booking):
        raise BookingError("You can't change this lesson.")
    if not booking.is_open:
        raise BookingError(f"This lesson can't be {verb} any more.")
    if not is_staff_role(user) and now > change_deadline(booking):
        hours = SiteSettings.load().cancellation_policy_hours
        raise BookingError(f"Lessons can be {verb} up to {hours} hours before they start. Please contact the studio.")


def cancel(*, user: User, booking: Booking, reason: str = "", now: datetime | None = None) -> Booking:
    now = now or timezone.now()
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking.pk)
        _check_change(user, booking, now, "cancelled")
        booking.status = Booking.Status.CANCELLED
        booking.cancelled_at = now
        booking.cancelled_by = user
        booking.cancellation_reason = reason.strip()[:500]
        booking.hold_expires_at = None
        booking.save()
        if booking.payment_method == Method.PACKAGE_CREDIT:
            credits.return_credit(booking, now)
        elif booking.payment_method == Method.PAYSTACK:
            from billing.payments import request_refund_for_cancelled

            request_refund_for_cancelled(booking, actor=user)
        events.booking_cancelled(booking, by=user)
    logger.info("booking cancelled", extra={"booking_id": booking.pk, "user_id": user.pk})
    return booking


def reschedule(*, user: User, booking: Booking, new_start: datetime, now: datetime | None = None) -> Booking:
    now = now or timezone.now()
    new_start = _aware(new_start)
    try:
        with transaction.atomic():
            _lock(booking.instructor)
            booking = Booking.objects.select_for_update().get(pk=booking.pk)
            _check_change(user, booking, now, "moved")
            release_expired_holds(booking.instructor, now)
            duration = booking.duration_minutes
            if not is_slot_free(booking.instructor, new_start, duration, now=now, exclude_booking_id=booking.pk):
                raise BookingError("That time isn't available. Please choose another time.")
            old_start = booking.start_at
            booking.start_at = new_start
            booking.end_at = new_start + timedelta(minutes=duration)
            booking.reschedule_count += 1
            booking.rescheduled_at = now
            booking.reminder_sent_at = None
            booking.save()
            events.booking_moved(booking, old_start, by=user)
    except IntegrityError as exc:
        raise _overlap_guard(exc) from exc
    logger.info("booking rescheduled", extra={"booking_id": booking.pk, "user_id": user.pk})
    return booking


def set_outcome(*, user: User, booking: Booking, status: str, now: datetime | None = None) -> Booking:
    """Instructor/admin marks a lesson that has started as completed or a no-show."""
    now = now or timezone.now()
    if not is_staff_role(user):
        raise BookingError("Only the studio can record lesson outcomes.")
    if status not in (Booking.Status.COMPLETED, Booking.Status.NO_SHOW):
        raise BookingError("Unknown outcome.")
    if booking.status != Booking.Status.CONFIRMED:
        raise BookingError("Only confirmed lessons can be marked.")
    if booking.start_at > now:
        raise BookingError("You can mark a lesson once it has started.")
    booking.status = status
    booking.save(update_fields=["status", "updated_at"])
    return booking
