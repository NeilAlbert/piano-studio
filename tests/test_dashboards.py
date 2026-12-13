from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from billing import credits
from billing.models import PackagePurchase, Payment
from bookings.models import Booking
from catalog.models import LessonType, Package, Program
from scheduling.models import AvailabilityException, AvailabilityRule, Weekday
from scheduling.slots import studio_today, studio_tz
from students.models import InstructorNote, ParentStudent, Student

pytestmark = pytest.mark.django_db


def local(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), tzinfo=studio_tz())


@pytest.fixture
def world(make_user):
    teacher = make_user("teacher@example.com", role=User.Role.INSTRUCTOR, first_name="Ama")
    AvailabilityRule.objects.create(
        instructor=teacher, day_of_week=Weekday.TUESDAY, start_time=time(16), end_time=time(20)
    )
    program = Program.objects.create(name="P", description="d")
    lesson = LessonType.objects.create(program=program, name="Standard 60", duration_minutes=60, price=Decimal("180"))
    parent = make_user("mum@example.com", role=User.Role.PARENT, first_name="Efua")
    kid = Student.objects.create(first_name="Kofi", last_name="Addo")
    ParentStudent.objects.create(parent=parent, student=kid)
    other_parent = make_user("dad@example.com", role=User.Role.PARENT)
    other_kid = Student.objects.create(first_name="Esi", last_name="Boateng")
    ParentStudent.objects.create(parent=other_parent, student=other_kid)
    return {
        "teacher": teacher,
        "lesson": lesson,
        "parent": parent,
        "kid": kid,
        "other_parent": other_parent,
        "other_kid": other_kid,
    }


def lesson_at(world, student, start, status="confirmed", payment_method="at_studio", **kw):
    return Booking.objects.create(
        student=student,
        instructor=world["teacher"],
        lesson_type=world["lesson"],
        payment_method=payment_method,
        amount=180,
        status=status,
        start_at=start,
        end_at=start + timedelta(hours=1),
        **kw,
    )


class TestFamilyDashboard:
    def test_shows_own_lessons_credits_and_unpaid(self, client, world):
        tomorrow = studio_today() + timedelta(days=1)
        lesson_at(world, world["kid"], local(tomorrow, 16))
        lesson_at(world, world["kid"], local(tomorrow, 18), status="pending", payment_method="paystack")
        lesson_at(world, world["other_kid"], local(tomorrow, 17))
        package = Package.objects.create(name="4-pack", lesson_type=world["lesson"], lesson_count=4, price=600)
        credits.activate(PackagePurchase.objects.create(user=world["parent"], package=package))
        client.force_login(world["parent"])
        response = client.get(reverse("accounts:dashboard"), follow=True)
        html = response.content.decode()
        assert "Welcome, Efua" in html and "Kofi Addo" in html and "Esi" not in html
        assert response.context["upcoming_count"] == 2 and response.context["credits_left"] == 4
        assert "reserved but not paid" in html

    def test_parent_without_children_is_prompted(self, client, make_user):
        client.force_login(make_user("new@example.com", role=User.Role.PARENT))
        assert b"Add a child" in client.get(reverse("accounts:member_home")).content

    def test_instructor_cannot_open_family_dashboard(self, client, world):
        client.force_login(world["teacher"])
        assert client.get(reverse("accounts:member_home")).status_code == 403


class TestInstructorDashboard:
    def test_today_stats_and_alerts(self, client, world):
        today = studio_today()
        now = timezone.now()
        later = lesson_at(world, world["kid"], now + timedelta(hours=1))
        if timezone.localtime(later.start_at).date() != today:  # late-night test run: keep it "today"
            later.start_at, later.end_at = local(today, 23), local(today, 23, 59)
            later.save()
        lesson_at(world, world["other_kid"], now - timedelta(hours=3))  # past, unmarked
        Payment.objects.create(
            user=world["parent"],
            booking=later,
            reference="BK-1",
            amount=180,
            currency="GHS",
            status="successful",
            paid_at=now,
            description="x",
        )
        client.force_login(world["teacher"])
        response = client.get(reverse("accounts:dashboard"), follow=True)
        html = response.content.decode()
        assert response.context["stats"]["revenue"] == 180
        assert "Kofi Addo" in html and "past lesson to mark" in html

    def test_families_cannot_open_instructor_pages(self, client, world):
        client.force_login(world["parent"])
        for name in ("accounts:instructor_home", "dashboards:students", "dashboards:payments"):
            assert client.get(reverse(name)).status_code == 403
        assert client.get(reverse("dashboards:student", args=[world["kid"].pk])).status_code == 403


class TestCalendar:
    def test_family_month_shows_only_their_lessons(self, client, world):
        day = studio_today() + timedelta(days=2)
        lesson_at(world, world["kid"], local(day, 16))
        lesson_at(world, world["other_kid"], local(day, 17))
        client.force_login(world["parent"])
        html = client.get(reverse("dashboards:calendar"), {"date": day.isoformat()}).content.decode()
        assert "16:00 Standard 60" in html and "17:00" not in html

    def test_cancelled_hidden_unless_asked(self, client, world):
        day = studio_today() + timedelta(days=2)
        lesson_at(world, world["kid"], local(day, 16), status="cancelled")
        client.force_login(world["parent"])
        assert b"cal-cancelled" not in client.get(reverse("dashboards:calendar"), {"date": day.isoformat()}).content
        assert (
            b"cal-cancelled"
            in client.get(reverse("dashboards:calendar"), {"date": day.isoformat(), "show": "all"}).content
        )

    def test_instructor_week_shows_everyone_and_blocked_days(self, client, world):
        day = studio_today() + timedelta(days=1)
        lesson_at(world, world["kid"], local(day, 16))
        lesson_at(world, world["other_kid"], local(day, 18))
        AvailabilityException.objects.create(
            instructor=world["teacher"],
            date=day + timedelta(days=1) if day.weekday() < 6 else day,
            type="blocked",
            reason="Exam board",
        )
        client.force_login(world["teacher"])
        response = client.get(reverse("dashboards:calendar"), {"view": "week", "date": day.isoformat()})
        html = response.content.decode()
        assert "Kofi Addo" in html and "Esi Boateng" in html and "Exam board" in html
        assert len(response.context["grid"]["days"]) == 7

    def test_month_grid_shape_and_bad_date(self, client, world):
        client.force_login(world["parent"])
        response = client.get(reverse("dashboards:calendar"), {"date": "not-a-date"})
        weeks = response.context["grid"]["weeks"]
        assert response.status_code == 200 and all(len(w) == 7 for w in weeks) and 4 <= len(weeks) <= 6
        assert weeks[0][0].date.weekday() == 0

    def test_month_edges_include_late_night_lessons(self, client, world):
        # A lesson at 23:30 on the last day of the month belongs to that day, in studio time.
        first = studio_today().replace(day=1)
        last_day = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        lesson_at(world, world["kid"], local(last_day, 23, 0))
        client.force_login(world["parent"])
        response = client.get(reverse("dashboards:calendar"), {"date": first.isoformat()})
        cell = next(d for w in response.context["grid"]["weeks"] for d in w if d.date == last_day)
        assert len(cell.lessons) == 1


class TestStudentsAndNotes:
    def test_list_search_and_next_lesson(self, client, world):
        lesson_at(world, world["kid"], timezone.now() + timedelta(days=2))
        lesson_at(world, world["kid"], timezone.now() - timedelta(days=7), status="completed")
        client.force_login(world["teacher"])
        response = client.get(reverse("dashboards:students"))
        kofi = next(s for s in response.context["students"] if s.pk == world["kid"].pk)
        assert kofi.next_lesson is not None and kofi.lessons_done == 1
        html = client.get(reverse("dashboards:students"), {"q": "dad@"}).content.decode()
        assert "Esi Boateng" in html and "Kofi Addo" not in html

    def test_private_notes(self, client, world, make_user):
        client.force_login(world["teacher"])
        url = reverse("dashboards:student", args=[world["kid"].pk])
        assert client.post(url, {"note": "Working on Für Elise, left hand slow"}).status_code == 302
        note = InstructorNote.objects.get()
        assert note.author == world["teacher"]
        assert "Für Elise" in client.get(url).content.decode()
        assert client.post(url, {"note": "x"}).status_code == 400  # too short

        # Parents never see notes, anywhere.
        client.force_login(world["parent"])
        assert client.get(url).status_code == 403
        for name in ("accounts:member_home", "bookings:list", "students:list"):
            assert "Für Elise" not in client.get(reverse(name)).content.decode()

        # Only the author (or an admin) can delete.
        client.force_login(make_user("other-teacher@example.com", role=User.Role.INSTRUCTOR))
        delete = reverse("dashboards:delete_note", args=[world["kid"].pk, note.pk])
        assert client.post(delete).status_code == 404
        client.force_login(world["teacher"])
        client.post(delete)
        assert not InstructorNote.objects.exists()


class TestInstructorAdmin:
    def test_instructor_can_manage_prices_but_not_money(self, client, world):
        client.force_login(world["teacher"])
        assert client.get(reverse("admin:catalog_lessontype_changelist")).status_code == 200
        assert client.get(reverse("admin:catalog_lessontype_change", args=[world["lesson"].pk])).status_code == 200
        assert client.get(reverse("admin:billing_payment_changelist")).status_code == 200  # can look
        assert client.get(reverse("admin:billing_refund_add")).status_code == 403  # can't create refunds
        assert client.get(reverse("admin:accounts_user_add")).status_code == 403  # can't create users
        changelist = client.get(reverse("admin:billing_refund_changelist")).content.decode()
        assert "send_through_paystack" not in changelist

    def test_payments_page(self, client, world):
        b = lesson_at(world, world["kid"], timezone.now() + timedelta(days=1))
        Payment.objects.create(
            user=world["parent"],
            booking=b,
            reference="BK-9",
            amount=180,
            currency="GHS",
            status="successful",
            paid_at=timezone.now(),
            description="Standard 60 for Kofi",
        )
        client.force_login(world["teacher"])
        response = client.get(reverse("dashboards:payments"))
        assert response.context["month_total"] == 180 and b"Standard 60 for Kofi" in response.content
