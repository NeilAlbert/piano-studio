from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from . import events


def send_reminders(now: datetime | None = None) -> int:
    """Queue a reminder for each confirmed lesson starting within the reminder window. Once per lesson time."""
    from bookings.models import Booking
    from content.models import SiteSettings

    now = now or timezone.now()
    hours = SiteSettings.load().reminder_hours
    if not hours:
        return 0
    due = Booking.objects.filter(
        status=Booking.Status.CONFIRMED,
        reminder_sent_at__isnull=True,
        start_at__gt=now,
        start_at__lte=now + timedelta(hours=hours),
    ).select_related("student", "lesson_type")
    count = 0
    for booking in due:
        with transaction.atomic():
            # Claim it first, so two overlapping runs can't both send.
            if Booking.objects.filter(pk=booking.pk, reminder_sent_at__isnull=True).update(reminder_sent_at=now):
                events.lesson_reminder(booking)
                count += 1
    return count
