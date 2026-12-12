from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.db import IntegrityError, connection, transaction
from django.urls import reverse

from accounts.models import User
from billing import credits
from billing.models import CreditLedgerEntry, PackagePurchase
from bookings import services
from bookings.models import Booking, BookingSeries
from catalog.models import LessonType, Package, Program
from scheduling.models import AvailabilityRule, Weekday
from scheduling.slots import free_slots, studio_today
from students.models import ParentStudent, Student

pytestmark = pytest.mark.django_db

ACCRA = ZoneInfo("Africa/Accra")
NOW = datetime(2027, 1, 4, 8, 0, tzinfo=UTC)  # Monday morning
TUE = date(2027, 1, 5)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=ACCRA)


@pytest.fixture
def instructor(make_user):
    teacher = make_user("teacher@example.com", role=User.Role.INSTRUCTOR)
    for day in (Weekday.TUESDAY, Weekday.THURSDAY):
        AvailabilityRule.objects.create(instructor=teacher, day_of_week=day, start_time=time(16), end_time=time(20))
    return teacher


@pytest.fixture
def catalog():
    program = Program.objects.create(name="Beginner", description="d")
    return {
        "std": LessonType.objects.create(
            program=program, name="Standard 60", duration_minutes=60, price=Decimal("180")
        ),
        "short": LessonType.objects.create(
            program=program, name="Standard 45", duration_minutes=45, price=Decimal("150")
        ),
        "trial": LessonType.objects.create(
            program=program, name="Trial", duration_minutes=30, price=Decimal("50"), is_trial=True
        ),
    }


@pytest.fixture
def parent(make_user):
    return make_user("mum@example.com", role=User.Role.PARENT)


@pytest.fixture
def child(parent):
    kid = Student.objects.create(first_name="Kofi", last_name="Mensah")
    ParentStudent.objects.create(parent=parent, student=kid)
    return kid


def make_purchase(user, lesson_type, lessons=4, now=NOW):
    package = Package.objects.create(name=f"{lessons}-pack", lesson_type=lesson_type, lesson_count=lessons, price=500)
    purchase = PackagePurchase.objects.create(user=user, package=package)
    credits.activate(purchase, now=now)
    return purchase


def book(user, student, lesson_type, start, method="paystack", now=NOW, **kw):
    return services.book(user=user, student=student, lesson_type=lesson_type, start=start, method=method, now=now, **kw)


class TestBooking:
    def test_online_booking_holds_slot_awaiting_payment(self, instructor, catalog, parent, child):
        b = book(parent, child, catalog["std"], at(TUE, 16))
        assert (b.status, b.payment_status, b.payment_method) == ("pending", "unpaid", "paystack")
        assert b.amount == Decimal("180") and b.end_at == at(TUE, 17)
        assert b.hold_expires_at == NOW + timedelta(minutes=30)
        assert b.instructor == instructor and b.booked_by == parent
        labels = [s.label for s in free_slots(instructor, TUE, TUE, 60, now=NOW)[TUE]]
        assert "16:00" not in labels and "16:30" not in labels and "17:00" in labels

    def test_credit_booking_confirms_and_spends_credit(self, instructor, catalog, parent, child):
        purchase = make_purchase(parent, catalog["std"], lessons=1)
        b = book(parent, child, catalog["std"], at(TUE, 16), method="package_credit", purchase=purchase)
        assert (b.status, b.payment_status) == ("confirmed", "paid")
        purchase.refresh_from_db()
        assert purchase.credits_remaining == 0 and purchase.status == "completed"
        assert list(purchase.ledger.values_list("change", "reason")) == [(-1, "lesson_redeemed"), (1, "purchase")]

    def test_credit_must_match_lesson_type(self, instructor, catalog, parent, child):
        purchase = make_purchase(parent, catalog["short"])
        with pytest.raises(services.BookingError, match="covers this lesson type"):
            book(parent, child, catalog["std"], at(TUE, 16), method="package_credit", purchase=purchase)
        purchase.refresh_from_db()
        assert purchase.credits_remaining == 4 and not Booking.objects.exists()

    def test_someone_elses_package_cannot_be_used(self, instructor, catalog, parent, child, make_user):
        stranger_purchase = make_purchase(make_user("x@example.com", role=User.Role.PARENT), catalog["std"])
        with pytest.raises(services.BookingError):
            book(parent, child, catalog["std"], at(TUE, 16), method="package_credit", purchase=stranger_purchase)

    def test_expired_package_cannot_be_used(self, instructor, catalog, parent, child):
        purchase = make_purchase(parent, catalog["std"], now=NOW - timedelta(days=90))  # 60-day validity
        with pytest.raises(services.BookingError):
            book(parent, child, catalog["std"], at(TUE, 16), method="package_credit", purchase=purchase)

    def test_only_own_students(self, instructor, catalog, child, make_user):
        other_parent = make_user("other@example.com", role=User.Role.PARENT)
        with pytest.raises(services.BookingError, match="can't book lessons for this student"):
            book(other_parent, child, catalog["std"], at(TUE, 16))

    def test_adult_student_books_for_self(self, instructor, catalog, make_user):
        adult = make_user("adult@example.com", role=User.Role.STUDENT)
        me = Student.objects.create(user=adult, first_name="Ama", last_name="O")
        assert book(adult, me, catalog["std"], at(TUE, 18)).student == me

    def test_pay_at_studio_is_staff_only(self, instructor, catalog, parent, child):
        with pytest.raises(services.BookingError):
            book(parent, child, catalog["std"], at(TUE, 16), method="at_studio")
        b = book(instructor, child, catalog["std"], at(TUE, 16), method="at_studio")
        assert (b.status, b.payment_status, b.hold_expires_at) == ("confirmed", "unpaid", None)

    @pytest.mark.parametrize("second_start, minutes", [((16, 0), 60), ((16, 30), 45), ((15, 30), 60)])
    def test_no_double_or_overlapping_booking(self, instructor, catalog, parent, child, second_start, minutes):
        book(parent, child, catalog["std"], at(TUE, 16))
        lesson = catalog["std"] if minutes == 60 else catalog["short"]
        with pytest.raises(services.BookingError, match="isn't available"):
            book(parent, child, lesson, at(TUE, *second_start))
        assert Booking.objects.count() == 1

    def test_outside_availability_or_off_grid(self, instructor, catalog, parent, child):
        for start in (at(TUE, 19, 30), at(TUE, 16, 15), at(date(2027, 1, 6), 16)):
            with pytest.raises(services.BookingError):
                book(parent, child, catalog["std"], start)

    def test_expired_hold_is_released(self, instructor, catalog, parent, child, make_user):
        first = book(parent, child, catalog["std"], at(TUE, 16))
        later = NOW + timedelta(minutes=31)
        other = make_user("dad@example.com", role=User.Role.PARENT)
        kid2 = Student.objects.create(first_name="Esi", last_name="B")
        ParentStudent.objects.create(parent=other, student=kid2)
        second = book(other, kid2, catalog["std"], at(TUE, 16), now=later)
        first.refresh_from_db()
        assert first.status == "cancelled" and "Payment wasn't completed" in first.cancellation_reason
        assert second.status == "pending"

    def test_one_trial_per_student(self, instructor, catalog, parent, child):
        first = book(parent, child, catalog["trial"], at(TUE, 16))
        with pytest.raises(services.BookingError, match="already had a trial"):
            book(parent, child, catalog["trial"], at(TUE, 18))
        services.cancel(user=parent, booking=first, now=NOW)
        assert book(parent, child, catalog["trial"], at(TUE, 18)).is_trial

    def test_rejects_bad_input(self, instructor, catalog, parent, child):
        with pytest.raises(services.BookingError):
            book(parent, child, catalog["std"], datetime(2027, 1, 5, 16))  # naive
        with pytest.raises(services.BookingError):
            book(parent, child, catalog["std"], at(TUE, 16), method="cash")
        catalog["std"].active = False
        catalog["std"].save()
        with pytest.raises(services.BookingError, match="isn't available any more"):
            book(parent, child, catalog["std"], at(TUE, 16))

    def test_closed_without_instructor(self, catalog, parent, child):
        with pytest.raises(services.BookingError, match="temporarily closed"):
            book(parent, child, catalog["std"], at(TUE, 16))


class TestSeries:
    def series(self, user, student, lesson_type, start, weeks, **kw):
        return services.book_series(
            user=user, student=student, lesson_type=lesson_type, start=start, weeks=weeks, now=NOW, **kw
        )

    def test_books_every_week_same_time(self, instructor, catalog, parent, child):
        s = self.series(parent, child, catalog["std"], at(TUE, 17), 4, method="paystack")
        starts = list(s.bookings.order_by("start_at").values_list("start_at", flat=True))
        assert starts == [at(TUE + timedelta(weeks=i), 17) for i in range(4)]

    def test_all_or_nothing_when_a_week_clashes(self, instructor, catalog, parent, child):
        clash_day = TUE + timedelta(weeks=2)
        book(instructor, child, catalog["std"], at(clash_day, 17), method="at_studio")
        with pytest.raises(services.SeriesConflict) as err:
            self.series(parent, child, catalog["std"], at(TUE, 17), 4, method="paystack")
        assert err.value.dates == [clash_day]
        assert not BookingSeries.objects.exists() and Booking.objects.count() == 1

    def test_series_with_credits(self, instructor, catalog, parent, child):
        purchase = make_purchase(parent, catalog["std"], lessons=4)
        self.series(parent, child, catalog["std"], at(TUE, 16), 4, method="package_credit", purchase=purchase)
        purchase.refresh_from_db()
        assert purchase.credits_remaining == 0
        assert Booking.objects.filter(status="confirmed").count() == 4

    def test_not_enough_credits(self, instructor, catalog, parent, child):
        purchase = make_purchase(parent, catalog["std"], lessons=4)
        with pytest.raises(services.BookingError, match="4 credit"):
            self.series(parent, child, catalog["std"], at(TUE, 16), 5, method="package_credit", purchase=purchase)

    @pytest.mark.parametrize("weeks", [1, 17])
    def test_length_limits(self, instructor, catalog, parent, child, weeks):
        with pytest.raises(services.BookingError, match="2 to 16 weeks"):
            self.series(parent, child, catalog["std"], at(TUE, 16), weeks, method="paystack")

    def test_no_trial_series(self, instructor, catalog, parent, child):
        with pytest.raises(services.BookingError, match="trial"):
            self.series(parent, child, catalog["trial"], at(TUE, 16), 2, method="paystack")


class TestCancelAndReschedule:
    def test_cancel_returns_credit_once(self, instructor, catalog, parent, child):
        purchase = make_purchase(parent, catalog["std"], lessons=1)
        b = book(parent, child, catalog["std"], at(TUE, 16), method="package_credit", purchase=purchase)
        services.cancel(user=parent, booking=b, reason="Sick", now=NOW)
        purchase.refresh_from_db()
        assert purchase.credits_remaining == 1 and purchase.status == "active"
        b.refresh_from_db()
        assert (b.status, b.cancelled_by, b.cancellation_reason) == ("cancelled", parent, "Sick")
        with pytest.raises(services.BookingError, match="can't be cancelled any more"):
            services.cancel(user=parent, booking=b, now=NOW)
        assert credits.return_credit(b) is False  # already returned
        assert CreditLedgerEntry.objects.filter(booking=b, reason="lesson_returned").count() == 1
        assert "16:00" in [s.label for s in free_slots(instructor, TUE, TUE, 60, now=NOW)[TUE]]

    def test_policy_window_for_families_not_staff(self, instructor, catalog, parent, child):
        b = book(parent, child, catalog["std"], at(TUE, 16))
        late = at(TUE, 9)  # 7 hours before, policy is 24
        with pytest.raises(services.BookingError, match="24 hours"):
            services.cancel(user=parent, booking=b, now=late)
        assert not services.can_change(parent, b, now=late)
        assert services.can_change(instructor, b, now=late)
        services.cancel(user=instructor, booking=b, now=late)

    def test_strangers_cannot_cancel(self, instructor, catalog, parent, child, make_user):
        b = book(parent, child, catalog["std"], at(TUE, 16))
        with pytest.raises(services.BookingError):
            services.cancel(user=make_user("x@example.com", role=User.Role.PARENT), booking=b, now=NOW)

    def test_reschedule_to_free_time(self, instructor, catalog, parent, child):
        b = book(parent, child, catalog["std"], at(TUE, 16))
        b.reminder_sent_at = NOW
        b.save()
        services.reschedule(user=parent, booking=b, new_start=at(TUE, 16, 30), now=NOW)  # overlaps only itself
        b.refresh_from_db()
        assert (b.start_at, b.end_at, b.reschedule_count, b.reminder_sent_at) == (
            at(TUE, 16, 30),
            at(TUE, 17, 30),
            1,
            None,
        )

    def test_reschedule_into_someone_else(self, instructor, catalog, parent, child):
        b = book(parent, child, catalog["std"], at(TUE, 16))
        book(instructor, child, catalog["std"], at(TUE, 18), method="at_studio")
        with pytest.raises(services.BookingError, match="isn't available"):
            services.reschedule(user=parent, booking=b, new_start=at(TUE, 17, 30), now=NOW)
        b.refresh_from_db()
        assert b.start_at == at(TUE, 16)

    def test_reschedule_respects_policy(self, instructor, catalog, parent, child):
        b = book(parent, child, catalog["std"], at(TUE, 16))
        with pytest.raises(services.BookingError, match="24 hours"):
            services.reschedule(user=parent, booking=b, new_start=at(date(2027, 1, 7), 16), now=at(TUE, 9))

    def test_outcomes(self, instructor, catalog, parent, child):
        b = book(instructor, child, catalog["std"], at(TUE, 16), method="at_studio")
        with pytest.raises(services.BookingError, match="once it has started"):
            services.set_outcome(user=instructor, booking=b, status="completed", now=NOW)
        with pytest.raises(services.BookingError):
            services.set_outcome(user=parent, booking=b, status="completed", now=at(TUE, 17))
        services.set_outcome(user=instructor, booking=b, status="no_show", now=at(TUE, 17))
        assert Booking.objects.get(pk=b.pk).status == "no_show"


@pytest.mark.skipif(connection.vendor != "postgresql", reason="exclusion constraint is PostgreSQL-only")
def test_database_refuses_overlapping_lessons(instructor, catalog, child):
    common = {
        "student": child,
        "instructor": instructor,
        "lesson_type": catalog["std"],
        "payment_method": "at_studio",
        "amount": 180,
        "status": "confirmed",
    }
    Booking.objects.create(start_at=at(TUE, 16), end_at=at(TUE, 17), **common)
    with pytest.raises(IntegrityError, match="booking_no_overlap"), transaction.atomic():
        Booking.objects.create(start_at=at(TUE, 16, 30), end_at=at(TUE, 17, 30), **common)
    # Back-to-back is fine, and cancelled lessons don't block.
    Booking.objects.create(start_at=at(TUE, 17), end_at=at(TUE, 18), **common)
    Booking.objects.create(start_at=at(TUE, 16, 30), end_at=at(TUE, 17, 30), **{**common, "status": "cancelled"})


# --- pages ------------------------------------------------------------------------------


def next_tuesday(min_days=3) -> date:
    day = studio_today() + timedelta(days=min_days)
    while day.weekday() != Weekday.TUESDAY:
        day += timedelta(days=1)
    return day


class TestPages:
    def test_parent_without_children_is_sent_to_add_one(self, client, parent):
        client.force_login(parent)
        assert client.get(reverse("bookings:book"))["Location"] == reverse("students:list")

    def test_add_and_edit_child(self, client, parent):
        client.force_login(parent)
        response = client.post(
            reverse("students:list"),
            {"first_name": "Esi", "last_name": "M", "skill_level": "beginner", "preferred_format": "either"},
        )
        assert response.status_code == 302
        kid = Student.objects.get(first_name="Esi")
        assert list(kid.parents.all()) == [parent]
        client.post(
            reverse("students:edit", args=[kid.pk]),
            {"first_name": "Esi", "last_name": "Mensah", "skill_level": "intermediate", "preferred_format": "online"},
        )
        kid.refresh_from_db()
        assert kid.skill_level == "intermediate"

    def test_cannot_edit_someone_elses_child(self, client, child, make_user):
        client.force_login(make_user("x@example.com", role=User.Role.PARENT))
        assert client.get(reverse("students:edit", args=[child.pk])).status_code == 404

    def test_student_gets_own_profile(self, client, make_user):
        adult = make_user("adult@example.com", role=User.Role.STUDENT, first_name="Ama")
        client.force_login(adult)
        assert client.get(reverse("bookings:book")).status_code == 200
        assert Student.objects.get(user=adult).first_name == "Ama"

    def test_full_booking_flow(self, client, instructor, catalog, parent, child):
        client.force_login(parent)
        day = next_tuesday()
        page = client.get(
            reverse("bookings:book"), {"student": child.pk, "lesson_type": catalog["std"].pk, "date": day.isoformat()}
        )
        html = page.content.decode()
        assert html.count('class="slot"') == 7
        start = at(day, 17).isoformat()
        assert start in html
        response = client.post(
            reverse("bookings:book"),
            {
                "student": child.pk,
                "lesson_type": catalog["std"].pk,
                "date": day.isoformat(),
                "start": start,
                "method": "paystack",
                "weeks": 1,
                "notes": "Bring book",
            },
        )
        booking = Booking.objects.get()
        assert response["Location"] == reverse("bookings:detail", args=[booking.pk])
        assert booking.student_notes == "Bring book"
        listing = client.get(reverse("bookings:list")).content.decode()
        assert "Awaiting payment" in listing and "Kofi Mensah" in listing

    def test_booking_a_taken_time_shows_error(self, client, instructor, catalog, parent, child):
        client.force_login(parent)
        day = next_tuesday()
        data = {
            "student": child.pk,
            "lesson_type": catalog["std"].pk,
            "date": day.isoformat(),
            "start": at(day, 17).isoformat(),
            "method": "paystack",
            "weeks": 1,
        }
        client.post(reverse("bookings:book"), data)
        response = client.post(reverse("bookings:book"), data)
        assert response.status_code == 400
        assert b"isn&#x27;t available" in response.content
        assert Booking.objects.count() == 1

    def test_cannot_post_for_someone_elses_child(self, client, instructor, catalog, child, make_user):
        client.force_login(make_user("x@example.com", role=User.Role.PARENT))
        day = next_tuesday()
        client.post(
            reverse("bookings:book"),
            {
                "student": child.pk,
                "lesson_type": catalog["std"].pk,
                "date": day.isoformat(),
                "start": at(day, 17).isoformat(),
                "method": "paystack",
                "weeks": 1,
            },
        )
        assert not Booking.objects.exists()

    def test_detail_cancel_and_reschedule_pages(self, client, instructor, catalog, parent, child, make_user):
        day = next_tuesday()
        b = services.book(user=parent, student=child, lesson_type=catalog["std"], start=at(day, 16), method="paystack")
        stranger = make_user("x@example.com", role=User.Role.PARENT)
        client.force_login(stranger)
        assert client.get(reverse("bookings:detail", args=[b.pk])).status_code == 404
        assert client.post(reverse("bookings:cancel", args=[b.pk])).status_code == 404

        client.force_login(parent)
        page = client.get(reverse("bookings:reschedule", args=[b.pk]), {"date": day.isoformat()}).content.decode()
        assert at(day, 18).isoformat() in page
        client.post(
            reverse("bookings:reschedule", args=[b.pk]), {"start": at(day, 18).isoformat(), "date": day.isoformat()}
        )
        b.refresh_from_db()
        assert b.start_at == at(day, 18)
        client.post(reverse("bookings:cancel", args=[b.pk]), {"reason": "Holiday"})
        b.refresh_from_db()
        assert b.status == "cancelled"

    def test_instructor_records_outcome(self, client, instructor, catalog, child):
        past = Booking.objects.create(
            student=child,
            instructor=instructor,
            lesson_type=catalog["std"],
            payment_method="at_studio",
            amount=180,
            status="confirmed",
            start_at=at(studio_today() - timedelta(days=1), 16),
            end_at=at(studio_today() - timedelta(days=1), 17),
        )
        client.force_login(instructor)
        assert b"Record how lessons went" in client.get(reverse("bookings:instructor_list")).content
        client.post(reverse("bookings:outcome", args=[past.pk]), {"status": "completed"})
        past.refresh_from_db()
        assert past.status == "completed"

    def test_students_cannot_open_instructor_pages(self, client, parent):
        client.force_login(parent)
        assert client.get(reverse("bookings:instructor_list")).status_code == 403

    def test_packages_page(self, client, catalog, parent):
        make_purchase(parent, catalog["std"])
        client.force_login(parent)
        html = client.get(reverse("billing:packages")).content.decode()
        assert "4</strong> of 4 credits left" in html
