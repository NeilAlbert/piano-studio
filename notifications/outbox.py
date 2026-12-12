"""The email outbox: queue, render and send, with retries.

``enqueue`` writes a Notification inside the caller's transaction (so it disappears if the
change is rolled back) and tries to send it right after commit. Anything that fails is
retried by ``python manage.py process_notifications`` with growing gaps, up to 5 tries.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.html import strip_tags

from .models import Notification

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5

SUBJECTS = {
    "lessons_confirmed": "{count_label} confirmed",
    "lessons_reserved": "Complete payment to confirm your {count_label_lower}",
    "booking_cancelled": "Lesson cancelled: {lesson.when}",
    "booking_released": "Your reserved lesson time was released",
    "booking_moved": "Lesson moved to {lesson.when}",
    "lesson_reminder": "Reminder: {lesson.name} {lesson.when}",
    "payment_received": "Payment receipt {reference}",
    "refund_processed": "Your refund of {amount} is on its way",
    "studio_new_lessons": "New booking: {lesson.student} — {lesson.when}",
    "studio_lesson_cancelled": "Cancelled: {lesson.student} — {lesson.when}",
    "studio_lesson_moved": "Moved: {lesson.student} — now {lesson.when}",
    "studio_refund_requested": "Refund waiting for approval: {amount}",
    "studio_contact_message": "Website message: {subject}",
}


class _Attr(dict):
    """Lets subject templates use {lesson.when} on plain dicts."""

    def __getitem__(self, name):
        value = super().__getitem__(name)
        return _Attr(value) if isinstance(value, dict) else value

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


def enqueue(kind: str, *, to_email: str, user=None, context: dict | None = None, dedupe_key: str | None = None):
    if kind not in SUBJECTS:
        raise ValueError(f"unknown notification kind {kind!r}")
    if not to_email:
        return None
    try:
        with transaction.atomic():
            notification = Notification.objects.create(
                kind=kind, to_email=to_email, user=user, context=context or {}, dedupe_key=dedupe_key
            )
    except IntegrityError:
        return None  # already queued
    transaction.on_commit(lambda: send(notification.pk))
    return notification


def render(kind: str, context: dict) -> tuple[str, str, str]:
    from content.models import SiteSettings

    site = SiteSettings.load()
    full = {**context, "site": site, "STUDIO_NAME": settings.STUDIO_NAME, "SITE_URL": settings.SITE_URL}
    subject = SUBJECTS[kind].format_map(_Attr(context))
    subject = f"{settings.STUDIO_NAME}: {subject}".replace("\n", " ")[:200]
    html = render_to_string(f"notifications/email/{kind}.html", full)
    with_links = re.sub(r'<a href="([^"]+)"[^>]*>(.*?)</a>', r"\2: \1", html, flags=re.S)
    with_links = re.sub(r"<br\s*/?>|</(p|tr|h1|li)>", "\n", with_links)
    body = re.sub(r"[ \t]+\n", "\n", strip_tags(with_links))
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    text = render_to_string("notifications/email/_text.txt", {"body": body, **full})
    return subject, text, html


def send(pk: int) -> bool:
    """Send one notification if it's due. Returns True when it went out."""
    now = timezone.now()
    with transaction.atomic():
        notification = (
            Notification.objects.select_for_update(skip_locked=True)
            .filter(pk=pk, status=Notification.Status.PENDING)
            .first()
        )
        if notification is None or (notification.next_attempt_at and notification.next_attempt_at > now):
            return False
        try:
            subject, text, html = render(notification.kind, notification.context)
            message = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [notification.to_email])
            message.attach_alternative(html, "text/html")
            message.send()
        except Exception as exc:  # any provider/template error: record and retry later
            notification.attempts += 1
            notification.last_error = f"{type(exc).__name__}: {exc}"[:255]
            if notification.attempts >= MAX_ATTEMPTS:
                notification.status = Notification.Status.FAILED
            else:
                notification.next_attempt_at = now + timedelta(minutes=2**notification.attempts)
            notification.save()
            logger.warning("email %s failed (attempt %s)", notification.kind, notification.attempts, exc_info=True)
            return False
        notification.status = Notification.Status.SENT
        notification.sent_at = now
        notification.attempts += 1
        notification.last_error = ""
        notification.save()
        return True


def send_due(limit: int = 100) -> tuple[int, int]:
    """Send everything that is waiting and due. Returns (sent, still_failing)."""
    now = timezone.now()
    due = (
        Notification.objects.filter(status=Notification.Status.PENDING)
        .exclude(next_attempt_at__gt=now)
        .order_by("created_at")
        .values_list("pk", flat=True)[:limit]
    )
    sent = failed = 0
    for pk in list(due):
        if send(pk):
            sent += 1
        else:
            failed += 1
    return sent, failed
