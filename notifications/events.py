"""Who gets which email when something happens. Called from the booking and payment code.

Context is a snapshot of display text taken at the moment of the event, so an email says
what was true when it was queued even if it's retried later.
"""

from __future__ import annotations

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User

from .outbox import enqueue


def _url(name: str, *args) -> str:
    return f"{settings.SITE_URL}{reverse(name, args=args)}"


def _money(amount) -> str:
    from content.models import SiteSettings

    return f"{SiteSettings.load().currency_symbol} {amount:,.2f}"


def _when(dt) -> str:
    local = timezone.localtime(dt)
    return f"{local:%a %d %b %Y}, {local:%H:%M}"


def lesson(booking) -> dict:
    return {
        "id": booking.pk,
        "name": booking.lesson_type.name,
        "student": booking.student.full_name,
        "when": _when(booking.start_at),
        "until": f"{timezone.localtime(booking.end_at):%H:%M}",
        "minutes": booking.duration_minutes,
        "amount": _money(booking.amount),
        "url": _url("bookings:detail", booking.pk),
    }


def family(student) -> list[User]:
    """The student's own account (if any) and every parent — active users with an email only."""
    people = []
    if student.user_id and student.user.is_active:
        people.append(student.user)
    people += [p for p in student.parents.filter(is_active=True) if p not in people]
    return [p for p in people if p.email]


def _instructor_and_admins(instructor: User | None) -> list[User]:
    people = [instructor] if instructor and instructor.is_active and instructor.email else []
    return people


def _admins() -> list[User]:
    return list(User.objects.filter(role=User.Role.ADMIN, is_active=True).exclude(email=""))


def _to_each(kind: str, people, context: dict, key: str) -> None:
    for person in people:
        enqueue(
            kind,
            to_email=person.email,
            user=person,
            context={**context, "name": person.first_name or ""},
            dedupe_key=f"{key}:{person.pk}"[:160],
        )


def _lessons_context(bookings) -> dict:
    items = [lesson(b) for b in sorted(bookings, key=lambda b: b.start_at)]
    count = len(items)
    label = "Lesson" if count == 1 else f"{count} weekly lessons"
    return {
        "lessons": items,
        "lesson": items[0],
        "count": count,
        "count_label": label,
        "count_label_lower": label.lower(),
    }


def lessons_confirmed(bookings) -> None:
    bookings = list(bookings)
    if not bookings:
        return
    first = bookings[0]
    context = _lessons_context(bookings)
    ids = "-".join(str(b.pk) for b in bookings)
    _to_each("lessons_confirmed", family(first.student), context, f"confirmed:{ids}")
    _to_each("studio_new_lessons", _instructor_and_admins(first.instructor), context, f"studio-new:{ids}")


def lessons_reserved(bookings) -> None:
    bookings = list(bookings)
    if not bookings:
        return
    first = bookings[0]
    context = {
        **_lessons_context(bookings),
        "hold_until": f"{timezone.localtime(first.hold_expires_at):%H:%M on %d %b}" if first.hold_expires_at else "",
    }
    ids = "-".join(str(b.pk) for b in bookings)
    _to_each("lessons_reserved", family(first.student), context, f"reserved:{ids}")


def booking_cancelled(booking, by: User | None) -> None:
    from students.access import is_staff_role

    context = {
        "lesson": lesson(booking),
        "reason": booking.cancellation_reason,
        "by_studio": bool(by and is_staff_role(by)),
        "credit_returned": booking.payment_method == "package_credit",
        "refund_due": booking.payment_method == "paystack" and booking.payment_status == "paid",
    }
    _to_each("booking_cancelled", family(booking.student), context, f"cancelled:{booking.pk}")
    if not context["by_studio"]:
        _to_each(
            "studio_lesson_cancelled",
            _instructor_and_admins(booking.instructor),
            context,
            f"studio-cancel:{booking.pk}",
        )


def booking_released(booking) -> None:
    _to_each(
        "booking_released",
        family(booking.student),
        {"lesson": lesson(booking), "book_url": _url("bookings:book")},
        f"released:{booking.pk}",
    )


def booking_moved(booking, old_start, by: User | None) -> None:
    from students.access import is_staff_role

    context = {"lesson": lesson(booking), "old_when": _when(old_start)}
    key = f"moved:{booking.pk}:{booking.reschedule_count}"
    _to_each("booking_moved", family(booking.student), context, key)
    if not (by and is_staff_role(by)):
        _to_each("studio_lesson_moved", _instructor_and_admins(booking.instructor), context, f"studio-{key}")


def lesson_reminder(booking) -> None:
    key = f"reminder:{booking.pk}:{booking.start_at.isoformat()}"
    _to_each("lesson_reminder", family(booking.student), {"lesson": lesson(booking)}, key)


def payment_received(payment) -> None:
    payer = payment.user
    if not payer.email:
        return
    enqueue(
        "payment_received",
        to_email=payer.email,
        user=payer,
        context={
            "name": payer.first_name,
            "reference": payment.reference,
            "amount": _money(payment.amount),
            "description": payment.description,
            "paid_at": _when(payment.paid_at or timezone.now()),
            "receipt_url": _url("billing:receipt", payment.reference),
        },
        dedupe_key=f"paid:{payment.reference}",
    )


def refund_requested(refund) -> None:
    context = {
        "amount": _money(refund.amount),
        "reason": refund.reason,
        "reference": refund.payment.reference,
        "admin_url": _url("admin:billing_refund_change", refund.pk),
    }
    _to_each("studio_refund_requested", _admins(), context, f"refund-requested:{refund.pk}")


def refund_processed(refund) -> None:
    payer = refund.payment.user
    if not payer.email:
        return
    enqueue(
        "refund_processed",
        to_email=payer.email,
        user=payer,
        context={
            "name": payer.first_name,
            "amount": _money(refund.amount),
            "reason": refund.reason,
            "reference": refund.payment.reference,
        },
        dedupe_key=f"refunded:{refund.pk}",
    )


def contact_message(message) -> None:
    from content.models import SiteSettings

    enqueue(
        "studio_contact_message",
        to_email=SiteSettings.load().contact_email,
        context={
            "sender": message.name,
            "email": message.email,
            "phone": message.phone,
            "subject": message.subject,
            "message": message.message,
            "admin_url": _url("admin:content_contactmessage_change", message.pk),
        },
        dedupe_key=f"contact:{message.pk}",
    )
