from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from accounts.models import User
from catalog.models import LessonType, Program
from content.models import SiteSettings
from scheduling.models import AvailabilityException, AvailabilityRule, Weekday
from scheduling.slots import free_slots, is_slot_free, merge, studio_today, subtract

pytestmark = pytest.mark.django_db

ACCRA = ZoneInfo("Africa/Accra")  # UTC+0 all year
MONDAY_8AM = datetime(2027, 1, 4, 8, 0, tzinfo=UTC)  # "now" for most tests
TUESDAY = date(2027, 1, 5)
MONDAY = date(2027, 1, 4)


@pytest.fixture
def instructor(make_user):
    return make_user("teacher@example.com", role=User.Role.INSTRUCTOR)


def rule(instructor, day=Weekday.TUESDAY, start=16, end=20, **kw):
    return AvailabilityRule.objects.create(
        instructor=instructor, day_of_week=day, start_time=time(start), end_time=time(end), **kw
    )


def labels(instructor, day=TUESDAY, minutes=60, now=MONDAY_8AM, **kw):
    return [s.label for s in free_slots(instructor, day, day, minutes, now=now, **kw).get(day, [])]


class TestIntervalMaths:
    def test_merge_overlapping_and_touching(self):
        assert merge([(60, 120), (100, 180), (180, 200), (300, 360)]) == [(60, 200), (300, 360)]

    def test_merge_drops_empty(self):
        assert merge([(100, 100), (200, 150)]) == []

    def test_subtract_middle_edges_and_all(self):
        assert subtract([(0, 100)], [(40, 60)]) == [(0, 40), (60, 100)]
        assert subtract([(0, 100)], [(0, 30), (90, 120)]) == [(30, 90)]
        assert subtract([(0, 100)], [(0, 100)]) == []


class TestFreeSlots:
    def test_weekly_rule_every_30_minutes(self, instructor):
        rule(instructor)
        assert labels(instructor) == ["16:00", "16:30", "17:00", "17:30", "18:00", "18:30", "19:00"]

    def test_whole_lesson_must_fit_in_window(self, instructor):
        rule(instructor)
        assert labels(instructor, minutes=45)[-1] == "19:00"  # 19:30 would end at 20:15
        assert labels(instructor, minutes=240) == ["16:00"]
        assert labels(instructor, minutes=241) == []

    def test_other_weekdays_have_no_slots(self, instructor):
        rule(instructor)
        assert labels(instructor, day=date(2027, 1, 6)) == []  # Wednesday

    def test_paused_rule_offers_nothing(self, instructor):
        rule(instructor, active=False)
        assert labels(instructor) == []

    def test_whole_day_block(self, instructor):
        rule(instructor)
        AvailabilityException.objects.create(instructor=instructor, date=TUESDAY, type="blocked")
        assert labels(instructor) == []

    def test_partial_block_removes_overlapping_lessons(self, instructor):
        rule(instructor)
        AvailabilityException.objects.create(
            instructor=instructor, date=TUESDAY, type="blocked", start_time=time(17), end_time=time(18)
        )
        assert labels(instructor) == ["16:00", "18:00", "18:30", "19:00"]

    def test_extra_hours_on_a_day_off(self, instructor):
        AvailabilityException.objects.create(
            instructor=instructor, date=MONDAY, type="custom_available", start_time=time(10), end_time=time(12)
        )
        assert labels(instructor, day=MONDAY) == ["10:00", "10:30", "11:00"]

    def test_extra_hours_join_onto_weekly_window(self, instructor):
        rule(instructor, end=18)
        AvailabilityException.objects.create(
            instructor=instructor, date=TUESDAY, type="custom_available", start_time=time(18), end_time=time(19)
        )
        assert "17:30" in labels(instructor)  # 17:30–18:30 spans both windows
        assert labels(instructor)[-1] == "18:00"

    def test_duplicate_windows_do_not_duplicate_slots(self, instructor):
        rule(instructor)
        rule(instructor, start=18, end=20)
        found = labels(instructor)
        assert len(found) == len(set(found)) == 7

    def test_minimum_notice(self, instructor):
        rule(instructor)
        now = datetime(2027, 1, 5, 15, 30, tzinfo=UTC)  # Tuesday 15:30 in Accra
        assert labels(instructor, now=now)[0] == "17:30"  # 2 hours' notice by default
        SiteSettings.objects.filter(pk=1).update(min_notice_hours=0)
        assert labels(instructor, now=now)[0] == "16:00"

    def test_past_days_and_horizon(self, instructor):
        rule(instructor)
        assert labels(instructor, now=datetime(2027, 1, 6, 8, tzinfo=UTC)) == []  # Tuesday already gone
        SiteSettings.objects.filter(pk=1).update(booking_horizon_days=7)
        far_tuesday = TUESDAY + timedelta(days=14)
        assert free_slots(instructor, far_tuesday, far_tuesday, 60, now=MONDAY_8AM) == {}

    def test_range_spans_several_days(self, instructor):
        rule(instructor)
        rule(instructor, day=Weekday.SATURDAY, start=9, end=13)
        result = free_slots(instructor, MONDAY, MONDAY + timedelta(days=6), 60, now=MONDAY_8AM)
        assert sorted(result) == [TUESDAY, date(2027, 1, 9)]

    def test_busy_lessons_are_skipped(self, instructor):
        rule(instructor)
        busy = [(datetime(2027, 1, 5, 17, tzinfo=ACCRA), datetime(2027, 1, 5, 18, tzinfo=ACCRA))]
        assert labels(instructor, busy=busy) == ["16:00", "18:00", "18:30", "19:00"]

    def test_slots_are_aware_studio_times(self, instructor):
        rule(instructor)
        slot = free_slots(instructor, TUESDAY, TUESDAY, 60, now=MONDAY_8AM)[TUESDAY][0]
        assert slot.start == datetime(2027, 1, 5, 16, tzinfo=UTC)
        assert slot.end - slot.start == timedelta(minutes=60)

    def test_only_this_instructors_rules(self, instructor, make_user):
        other = make_user("other@example.com", role=User.Role.INSTRUCTOR)
        rule(other)
        assert labels(instructor) == []

    @override_settings(STUDIO_TIME_ZONE="Europe/London")
    def test_daylight_saving_gap_skips_missing_times(self, instructor):
        # Clocks jump from 01:00 to 02:00 on Sunday 28 March 2027 in London.
        sunday = date(2027, 3, 28)
        rule(instructor, day=Weekday.SUNDAY, start=0, end=4)
        found = free_slots(instructor, sunday, sunday, 30, now=datetime(2027, 3, 20, tzinfo=UTC))[sunday]
        assert [s.label for s in found] == ["00:00", "00:30", "02:00", "02:30", "03:00", "03:30"]
        assert found[2].start.utcoffset() == timedelta(hours=1)

    def test_is_slot_free(self, instructor):
        rule(instructor)
        assert is_slot_free(instructor, datetime(2027, 1, 5, 16, tzinfo=ACCRA), 60, now=MONDAY_8AM)
        assert not is_slot_free(instructor, datetime(2027, 1, 5, 16, 15, tzinfo=ACCRA), 60, now=MONDAY_8AM)
        assert not is_slot_free(instructor, datetime(2027, 1, 5, 19, 30, tzinfo=ACCRA), 60, now=MONDAY_8AM)


class TestModelRules:
    def test_rule_end_must_follow_start(self, instructor):
        from django.db import IntegrityError

        with pytest.raises(IntegrityError):
            rule(instructor, start=18, end=17)

    def test_extra_hours_need_times(self, instructor):
        from django.db import IntegrityError

        with pytest.raises(IntegrityError):
            AvailabilityException.objects.create(instructor=instructor, date=TUESDAY, type="custom_available")


def next_weekday(weekday: int, min_days_ahead: int = 2) -> date:
    day = studio_today() + timedelta(days=min_days_ahead)
    while day.weekday() != weekday:
        day += timedelta(days=1)
    return day


class TestInstructorPage:
    url = reverse("scheduling:availability")

    def test_only_instructors(self, client, make_user):
        client.force_login(make_user("kid@example.com", role=User.Role.STUDENT))
        assert client.get(self.url).status_code == 403

    def test_add_rule_and_preview(self, client, instructor):
        client.force_login(instructor)
        response = client.post(
            reverse("scheduling:add_rule"), {"day_of_week": Weekday.TUESDAY, "start_time": "16:00", "end_time": "18:00"}
        )
        assert response.status_code == 302
        assert AvailabilityRule.objects.filter(instructor=instructor).count() == 1
        html = client.get(self.url).content.decode()
        assert "Tuesday" in html and "16:00" in html

    def test_invalid_rule_shows_error(self, client, instructor):
        client.force_login(instructor)
        response = client.post(
            reverse("scheduling:add_rule"), {"day_of_week": Weekday.TUESDAY, "start_time": "18:00", "end_time": "17:00"}
        )
        assert response.status_code == 400
        assert b"End time must be after start time" in response.content
        assert not AvailabilityRule.objects.exists()

    def test_paused_rule_stays_listed_and_can_be_resumed(self, client, instructor):
        # Regression for the PHP bug where paused windows vanished from this page.
        r = rule(instructor)
        client.force_login(instructor)
        client.post(reverse("scheduling:toggle_rule", args=[r.pk]))
        html = client.get(self.url).content.decode()
        assert "Paused" in html and "Resume" in html
        client.post(reverse("scheduling:toggle_rule", args=[r.pk]))
        r.refresh_from_db()
        assert r.active

    def test_cannot_touch_another_instructors_rule(self, client, instructor, make_user):
        other_rule = rule(make_user("other@example.com", role=User.Role.INSTRUCTOR))
        client.force_login(instructor)
        assert client.post(reverse("scheduling:toggle_rule", args=[other_rule.pk])).status_code == 404
        assert client.post(reverse("scheduling:delete_rule", args=[other_rule.pk])).status_code == 404
        assert AvailabilityRule.objects.filter(pk=other_rule.pk, active=True).exists()

    def test_get_cannot_change_anything(self, client, instructor):
        r = rule(instructor)
        client.force_login(instructor)
        assert client.get(reverse("scheduling:delete_rule", args=[r.pk])).status_code == 405

    def test_block_whole_day_and_remove(self, client, instructor):
        client.force_login(instructor)
        day = next_weekday(Weekday.TUESDAY)
        response = client.post(reverse("scheduling:add_exception"), {"date": day.isoformat(), "type": "blocked"})
        assert response.status_code == 302
        exc = AvailabilityException.objects.get()
        assert exc.is_full_day
        client.post(reverse("scheduling:delete_exception", args=[exc.pk]))
        assert not AvailabilityException.objects.exists()

    @pytest.mark.parametrize(
        "data, message",
        [
            ({"type": "custom_available"}, b"Extra hours need a start and end time"),
            ({"type": "blocked", "start_time": "10:00"}, b"or neither for a whole-day block"),
            ({"type": "blocked", "start_time": "12:00", "end_time": "11:00"}, b"End time must be after start time"),
        ],
    )
    def test_invalid_exceptions(self, client, instructor, data, message):
        client.force_login(instructor)
        response = client.post(
            reverse("scheduling:add_exception"), {"date": next_weekday(Weekday.MONDAY).isoformat(), **data}
        )
        assert response.status_code == 400
        assert message in response.content
        assert not AvailabilityException.objects.exists()

    def test_past_date_rejected(self, client, instructor):
        client.force_login(instructor)
        yesterday = studio_today() - timedelta(days=1)
        response = client.post(reverse("scheduling:add_exception"), {"date": yesterday.isoformat(), "type": "blocked"})
        assert response.status_code == 400


class TestSlotsEndpoint:
    @pytest.fixture
    def lesson(self):
        program = Program.objects.create(name="P", description="d")
        return LessonType.objects.create(program=program, name="Standard 60", duration_minutes=60, price=180)

    def get(self, client, **params):
        return client.get(reverse("scheduling:slots"), params)

    def test_lists_free_times(self, client, instructor, lesson, make_user):
        rule(instructor)
        client.force_login(make_user("kid@example.com"))
        day = next_weekday(Weekday.TUESDAY)
        html = self.get(client, date=day.isoformat(), lesson_type=lesson.pk).content.decode()
        assert html.count('class="slot"') == 7
        assert "16:00" in html

    def test_requires_login(self, client, lesson):
        assert self.get(client, date="2027-01-05", lesson_type=lesson.pk).status_code == 302

    @pytest.mark.parametrize(
        "params", [{"date": "nope", "lesson_type": 1}, {"date": "2027-01-05", "lesson_type": "x"}, {}]
    )
    def test_bad_input(self, client, make_user, params):
        client.force_login(make_user("kid@example.com"))
        assert self.get(client, **params).status_code == 400

    def test_inactive_lesson_type_404(self, client, make_user, lesson):
        lesson.active = False
        lesson.save()
        client.force_login(make_user("kid@example.com"))
        assert self.get(client, date="2027-01-05", lesson_type=lesson.pk).status_code == 404

    def test_beyond_horizon_explains(self, client, instructor, lesson, make_user):
        rule(instructor)
        client.force_login(make_user("kid@example.com"))
        far = studio_today() + timedelta(days=400)
        html = self.get(client, date=far.isoformat(), lesson_type=lesson.pk).content.decode()
        assert "Bookings open up to 60 days ahead" in html

    def test_no_instructor_means_closed(self, client, lesson, make_user):
        client.force_login(make_user("kid@example.com"))
        html = self.get(client, date=next_weekday(Weekday.TUESDAY).isoformat(), lesson_type=lesson.pk).content.decode()
        assert "Booking is temporarily closed" in html


def test_seed_gives_instructor_default_hours(instructor):
    call_command("seed_studio", verbosity=0)
    rules = AvailabilityRule.objects.filter(instructor=instructor)
    assert rules.count() == 5
    call_command("seed_studio", verbosity=0)  # no duplicates on re-run
    assert rules.count() == 5
