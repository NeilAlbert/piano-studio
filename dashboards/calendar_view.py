"""Month and week grids of lessons, in studio time."""

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.utils import timezone

from scheduling.slots import studio_today, studio_tz


@dataclass
class Day:
    date: date
    in_month: bool = True
    lessons: list = field(default_factory=list)
    blocks: list = field(default_factory=list)

    @property
    def is_today(self) -> bool:
        return self.date == studio_today()


def parse_day(value: str | None) -> date:
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        return studio_today()


def _range(first: date, last: date) -> tuple[datetime, datetime]:
    tz = studio_tz()
    return datetime.combine(first, time.min, tzinfo=tz), datetime.combine(last + timedelta(days=1), time.min, tzinfo=tz)


def _fill(days: list[Day], bookings, exceptions) -> None:
    by_date = {d.date: d for d in days}
    for booking in bookings:
        day = by_date.get(timezone.localtime(booking.start_at).date())
        if day:
            day.lessons.append(booking)
    for exc in exceptions:
        day = by_date.get(exc.date)
        if day:
            day.blocks.append(exc)


def month_grid(anchor: date, bookings_qs, exceptions_qs=None) -> dict:
    weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(anchor.year, anchor.month)
    first, last = weeks[0][0], weeks[-1][-1]
    start, end = _range(first, last)
    days = [Day(d, in_month=d.month == anchor.month) for week in weeks for d in week]
    bookings = bookings_qs.filter(start_at__gte=start, start_at__lt=end).order_by("start_at")
    exceptions = exceptions_qs.filter(date__range=(first, last)) if exceptions_qs is not None else []
    _fill(days, bookings, exceptions)
    month_start = anchor.replace(day=1)
    return {
        "weeks": [days[i : i + 7] for i in range(0, len(days), 7)],
        "title": f"{month_start:%B %Y}",
        "prev": (month_start - timedelta(days=1)).replace(day=1),
        "next": (month_start + timedelta(days=32)).replace(day=1),
    }


def week_grid(anchor: date, bookings_qs, exceptions_qs=None) -> dict:
    monday = anchor - timedelta(days=anchor.weekday())
    days = [Day(monday + timedelta(days=i)) for i in range(7)]
    start, end = _range(days[0].date, days[-1].date)
    bookings = bookings_qs.filter(start_at__gte=start, start_at__lt=end).order_by("start_at")
    exceptions = exceptions_qs.filter(date__range=(days[0].date, days[-1].date)) if exceptions_qs is not None else []
    _fill(days, bookings, exceptions)
    return {
        "days": days,
        "title": f"Week of {monday:%d %b %Y}",
        "prev": monday - timedelta(days=7),
        "next": monday + timedelta(days=7),
    }
