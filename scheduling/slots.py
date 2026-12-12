"""Work out which lesson start times are free.

How a day's free slots are found, in studio-local wall-clock time:

1. Open windows = the instructor's *active* weekly rules for that weekday, plus any
   "extra hours" exceptions on that date. Overlapping or touching windows are merged,
   so a lesson may run from a weekly window straight into extra hours.
2. A whole-day block removes the day. Partial blocks are cut out of the open windows.
3. Start times step through each window every ``slot_step_minutes`` from the window's
   start, and a slot is offered only if the *whole lesson* fits inside the window.
4. Slots that start before ``now + min_notice_hours``, dates past the booking horizon,
   and slots overlapping a busy interval (an existing lesson) are dropped.

Everything returned is timezone-aware in the studio time zone. On a daylight-saving
change, start times that don't exist on the clock that day are skipped, and an ambiguous
time uses its first occurrence. (Ghana has no DST; this matters only if the studio's zone
changes.)
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from accounts.models import User
from content.models import SiteSettings

from .models import AvailabilityException, AvailabilityRule

Minutes = tuple[int, int]  # [start, end) in minutes after local midnight
Interval = tuple[datetime, datetime]  # aware [start, end)


@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime

    @property
    def label(self) -> str:
        return f"{self.start:%H:%M}"


def studio_tz() -> ZoneInfo:
    return ZoneInfo(settings.STUDIO_TIME_ZONE)


def studio_today(now: datetime | None = None) -> date:
    return (now or timezone.now()).astimezone(studio_tz()).date()


def studio_instructor() -> User | None:
    """The studio has a single teaching instructor (as on the PHP site): the first active one."""
    return User.objects.filter(role=User.Role.INSTRUCTOR, is_active=True).order_by("pk").first()


def busy_intervals(
    instructor: User, start: datetime, end: datetime, *, now: datetime | None = None, exclude_booking_id=None
) -> list[Interval]:
    """Times the instructor is already teaching between ``start`` and ``end``.

    Counts confirmed lessons and pending ones whose payment hold hasn't run out.
    ``exclude_booking_id`` leaves out a lesson that is being moved.
    """
    from bookings.models import Booking  # bookings depends on this module

    lessons = Booking.objects.holding_time(now).filter(instructor=instructor, start_at__lt=end, end_at__gt=start)
    if exclude_booking_id is not None:
        lessons = lessons.exclude(pk=exclude_booking_id)
    return list(lessons.values_list("start_at", "end_at"))


# --- interval arithmetic on minutes of the day ------------------------------------------


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def merge(windows: Iterable[Minutes]) -> list[Minutes]:
    merged: list[Minutes] = []
    for start, end in sorted(w for w in windows if w[1] > w[0]):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def subtract(windows: list[Minutes], cuts: Iterable[Minutes]) -> list[Minutes]:
    result = windows
    for cut_start, cut_end in cuts:
        pieces: list[Minutes] = []
        for start, end in result:
            if cut_end <= start or cut_start >= end:
                pieces.append((start, end))
                continue
            if start < cut_start:
                pieces.append((start, cut_start))
            if cut_end < end:
                pieces.append((cut_end, end))
        result = pieces
    return result


def _local(day: date, minute_of_day: int, tz: ZoneInfo) -> datetime | None:
    """Aware local datetime, or None if that wall-clock time doesn't exist (DST gap)."""
    naive = datetime.combine(day, time(minute_of_day // 60, minute_of_day % 60))
    aware = naive.replace(tzinfo=tz, fold=0)
    if aware.astimezone(UTC).astimezone(tz).replace(tzinfo=None) != naive:
        return None
    return aware


# --- the engine ------------------------------------------------------------------------


def day_windows(
    day: date, rules: Iterable[AvailabilityRule], exceptions: Iterable[AvailabilityException]
) -> list[Minutes]:
    """Open teaching windows for one date, after exceptions (steps 1–2 above)."""
    todays = [e for e in exceptions if e.date == day]
    if any(e.type == AvailabilityException.Type.BLOCKED and e.is_full_day for e in todays):
        return []
    open_windows = [
        (_minutes(r.start_time), _minutes(r.end_time)) for r in rules if r.active and r.day_of_week == day.weekday()
    ]
    open_windows += [
        (_minutes(e.start_time), _minutes(e.end_time)) for e in todays if e.type == AvailabilityException.Type.EXTRA
    ]
    blocks = [
        (_minutes(e.start_time), _minutes(e.end_time))
        for e in todays
        if e.type == AvailabilityException.Type.BLOCKED and not e.is_full_day
    ]
    return subtract(merge(open_windows), blocks)


def free_slots(
    instructor: User,
    start_date: date,
    end_date: date,
    duration_minutes: int,
    *,
    now: datetime | None = None,
    busy: list[Interval] | None = None,
    site: SiteSettings | None = None,
    exclude_booking_id=None,
) -> dict[date, list[Slot]]:
    """Free lesson slots per date between ``start_date`` and ``end_date`` (inclusive)."""
    if duration_minutes <= 0:
        raise ValueError("duration_minutes must be positive")
    site = site or SiteSettings.load()
    tz = studio_tz()
    now = now or timezone.now()
    earliest = now + timedelta(hours=site.min_notice_hours)
    step = max(5, site.slot_step_minutes)

    today = studio_today(now)
    first = max(start_date, today)
    last = min(end_date, today + timedelta(days=site.booking_horizon_days))
    if first > last:
        return {}

    rules = list(AvailabilityRule.objects.filter(instructor=instructor, active=True))
    exceptions = list(AvailabilityException.objects.filter(instructor=instructor, date__range=(first, last)))
    if busy is None:
        range_start = datetime.combine(first, time.min, tzinfo=tz)
        range_end = datetime.combine(last + timedelta(days=1), time.min, tzinfo=tz)
        busy = busy_intervals(instructor, range_start, range_end, now=now, exclude_booking_id=exclude_booking_id)
    lesson = timedelta(minutes=duration_minutes)

    result: dict[date, list[Slot]] = {}
    day = first
    while day <= last:
        slots: list[Slot] = []
        for window_start, window_end in day_windows(day, rules, exceptions):
            minute = window_start
            while minute + duration_minutes <= window_end:
                start = _local(day, minute, tz)
                if start is not None and start >= earliest:
                    end = start + lesson
                    if not any(start < b_end and end > b_start for b_start, b_end in busy):
                        slots.append(Slot(start, end))
                minute += step
        if slots:
            result[day] = slots
        day += timedelta(days=1)
    return result


def is_slot_free(
    instructor: User, start: datetime, duration_minutes: int, *, now: datetime | None = None, exclude_booking_id=None
) -> bool:
    """Server-side re-check of one requested start time (never trust what the browser sent)."""
    local_start = start.astimezone(studio_tz())
    day_slots = free_slots(
        instructor,
        local_start.date(),
        local_start.date(),
        duration_minutes,
        now=now,
        exclude_booking_id=exclude_booking_id,
    )
    return any(slot.start == local_start for slot in day_slots.get(local_start.date(), []))
