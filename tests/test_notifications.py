from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.core import mail
from django.core.management import call_command
from django.db import transaction
from django.test import override_settings
from django.urls import reverse

from accounts.models import User
from billing import credits, paystack
from billing.models import PackagePurchase, Refund
from billing.payments import complete_refund, confirm, start_booking_checkout
from bookings import services
from bookings.models import Booking
from catalog.models import LessonType, Package, Program
from content.models import SiteSettings
from notifications import outbox
from notifications.events import family
from notifications.models import Notification
from notifications.reminders import send_reminders
from scheduling.models import AvailabilityRule, Weekday
from scheduling.slots import studio_today
from students.models import ParentStudent, Student

pytestmark = pytest.mark.django_db
ACCRA = ZoneInfo("Africa/Accra")


def at(day: date, hour: int) -> datetime:
    return datetime.combine(day, time(hour), tzinfo=ACCRA)


def next_tuesday() -> date:
    day = studio_today() + timedelta(days=3)
    while day.weekday() != Weekday.TUESDAY:
        day += timedelta(days=1)
    return day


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
    return {"teacher": teacher, "lesson": lesson, "parent": parent, "kid": kid}


def kinds():
    return sorted(Notification.objects.values_list("kind", "to_email"))


def book(world, method="paystack", hour=16, user=None, **kw):
    return services.book(
        user=user or world["parent"],
        student=world["kid"],
        lesson_type=world["lesson"],
        start=at(next_tuesday(), hour),
        method=method,
        **kw,
    )


class TestEvents:
    def test_confirmed_lesson_emails_family_and_teacher(self, world, django_capture_on_commit_callbacks):
        package = Package.objects.create(name="4", lesson_type=world["lesson"], lesson_count=4, price=600)
        purchase = PackagePurchase.objects.create(user=world["parent"], package=package)
        credits.activate(purchase)
        with django_capture_on_commit_callbacks(execute=True):
            book(world, method="package_credit", purchase=purchase)
        assert kinds() == [("lessons_confirmed", "mum@example.com"), ("studio_new_lessons", "teacher@example.com")]
        assert len(mail.outbox) == 2
        family_mail = next(m for m in mail.outbox if m.to == ["mum@example.com"])
        assert family_mail.subject.endswith("Lesson confirmed")
        html = family_mail.alternatives[0][0]
        assert "Hi Efua" in html and "Kofi Addo" in html and "16:00" in html
        assert "View lesson: http://localhost:8000/bookings/" in family_mail.body  # link survives in plain text

    def test_online_booking_asks_for_payment(self, world):
        book(world)
        assert kinds() == [("lessons_reserved", "mum@example.com")]
        assert Notification.objects.get().context["hold_until"]

    def test_series_is_one_email(self, world):
        services.book_series(
            user=world["parent"],
            student=world["kid"],
            lesson_type=world["lesson"],
            start=at(next_tuesday(), 17),
            weeks=3,
            method="paystack",
        )
        note = Notification.objects.get()
        assert note.kind == "lessons_reserved" and note.context["count"] == 3
        subject, _, html = outbox.render(note.kind, note.context)
        assert "3 weekly lessons" in subject and html.count("Standard 60 · Kofi Addo") == 3

    def test_cancel_by_family_tells_teacher_but_studio_cancel_does_not(self, world):
        b1 = book(world, hour=16)
        b2 = book(world, hour=18)
        Notification.objects.all().delete()
        services.cancel(user=world["parent"], booking=b1, reason="Sick")
        assert kinds() == [("booking_cancelled", "mum@example.com"), ("studio_lesson_cancelled", "teacher@example.com")]
        Notification.objects.all().delete()
        services.cancel(user=world["teacher"], booking=b2)
        assert kinds() == [("booking_cancelled", "mum@example.com")]
        assert Notification.objects.get().context["by_studio"] is True

    def test_move_emails_both_with_old_time(self, world):
        b = book(world)
        Notification.objects.all().delete()
        services.reschedule(user=world["parent"], booking=b, new_start=at(next_tuesday(), 18))
        assert [k for k, _ in kinds()] == ["booking_moved", "studio_lesson_moved"]
        assert "16:00" in Notification.objects.first().context["old_when"]

    def test_released_hold_tells_family(self, world):
        b = book(world)
        Booking.objects.filter(pk=b.pk).update(hold_expires_at=datetime.now(UTC) - timedelta(minutes=1))
        services.release_expired_holds()
        assert Notification.objects.filter(kind="booking_released").count() == 1

    def test_contact_message_goes_to_studio(self, client):
        client.post(
            reverse("content:contact"),
            {"name": "Kofi", "email": "k@example.com", "subject": "Jazz?", "message": "Do you teach jazz piano?"},
        )
        note = Notification.objects.get()
        assert (note.kind, note.to_email) == ("studio_contact_message", SiteSettings.load().contact_email)
        _, _, html = outbox.render(note.kind, note.context)
        assert "Hi Kofi" not in html and "Do you teach jazz piano?" in html

    def test_user_content_is_escaped(self, world):
        world["kid"].first_name = "<b>Kofi</b>"
        world["kid"].save()
        book(world)
        _, _, html = outbox.render("lessons_reserved", Notification.objects.get().context)
        assert "<b>Kofi</b>" not in html and "&lt;b&gt;Kofi&lt;/b&gt;" in html


class TestPaymentEmails:
    @pytest.fixture
    def paid(self, world, monkeypatch, settings):
        settings.PAYSTACK_SECRET_KEY = "sk_test_unit"
        sent = {}
        monkeypatch.setattr(
            paystack,
            "initialize",
            lambda **kw: sent.setdefault("kw", kw) and {"authorization_url": "https://checkout.paystack.com/x"},
        )
        monkeypatch.setattr(
            paystack,
            "verify",
            lambda ref: {"status": "success", "amount": sent["kw"]["amount_subunits"], "currency": "GHS", "id": 1},
        )
        monkeypatch.setattr(paystack, "refund", lambda **kw: {"id": 9})
        booking = book(world)
        payment = start_booking_checkout(user=world["parent"], booking=booking, callback_url="https://x/cb")
        Notification.objects.all().delete()
        confirm(payment.reference)
        booking.refresh_from_db()
        return booking, payment

    def test_payment_sends_receipt_and_confirmation(self, paid):
        assert [k for k, _ in kinds()] == ["lessons_confirmed", "payment_received", "studio_new_lessons"]
        receipt = Notification.objects.get(kind="payment_received")
        assert receipt.context["receipt_url"].endswith(f"/payments/{paid[1].reference}/")

    def test_refund_request_alerts_admins_and_payer_hears_when_done(self, paid, world, make_user):
        make_user("owner@example.com", role=User.Role.ADMIN)
        Notification.objects.all().delete()
        services.cancel(user=world["parent"], booking=paid[0])
        assert ("studio_refund_requested", "owner@example.com") in kinds()
        complete_refund(Refund.objects.get())
        assert ("refund_processed", "mum@example.com") in kinds()


class TestReminders:
    def confirmed(self, world, start):
        return Booking.objects.create(
            student=world["kid"],
            instructor=world["teacher"],
            lesson_type=world["lesson"],
            payment_method="at_studio",
            amount=180,
            status="confirmed",
            start_at=start,
            end_at=start + timedelta(hours=1),
        )

    def test_reminder_once_within_window(self, world):
        now = datetime.now(UTC)
        soon = self.confirmed(world, now + timedelta(hours=5))
        self.confirmed(world, now + timedelta(hours=30))  # too far ahead
        assert send_reminders(now) == 1
        assert send_reminders(now) == 0
        assert Notification.objects.get().context["lesson"]["id"] == soon.pk

    def test_moved_lesson_gets_new_reminder(self, world):
        now = datetime.now(UTC)
        b = self.confirmed(world, now + timedelta(hours=5))
        send_reminders(now)
        Booking.objects.filter(pk=b.pk).update(
            start_at=now + timedelta(hours=6), end_at=now + timedelta(hours=7), reminder_sent_at=None
        )
        assert send_reminders(now) == 1
        assert Notification.objects.filter(kind="lesson_reminder").count() == 2

    def test_pending_and_switched_off(self, world):
        now = datetime.now(UTC)
        b = self.confirmed(world, now + timedelta(hours=5))
        Booking.objects.filter(pk=b.pk).update(status="pending")
        assert send_reminders(now) == 0
        Booking.objects.filter(pk=b.pk).update(status="confirmed")
        SiteSettings.objects.filter(pk=1).update(reminder_hours=0)
        assert send_reminders(now) == 0


class TestOutbox:
    def test_duplicates_are_ignored(self):
        outbox.enqueue("booking_released", to_email="a@example.com", context={"lesson": {}}, dedupe_key="k")
        outbox.enqueue("booking_released", to_email="a@example.com", context={"lesson": {}}, dedupe_key="k")
        assert Notification.objects.count() == 1

    def test_rolled_back_change_sends_nothing(self):
        with pytest.raises(RuntimeError), transaction.atomic():
            outbox.enqueue("booking_released", to_email="a@example.com", context={"lesson": {}})
            raise RuntimeError
        assert not Notification.objects.exists()

    def test_unknown_kind_rejected(self):
        with pytest.raises(ValueError):
            outbox.enqueue("nope", to_email="a@example.com")

    @override_settings(EMAIL_BACKEND="tests.test_notifications.BrokenBackend")
    def test_failures_back_off_then_give_up(self):
        note = outbox.enqueue("booking_released", to_email="a@example.com", context={"lesson": {"when": "x"}})
        assert outbox.send(note.pk) is False
        note.refresh_from_db()
        assert (note.status, note.attempts) == ("pending", 1) and note.next_attempt_at
        assert outbox.send_due() == (0, 0)  # not due yet
        for _ in range(4):
            Notification.objects.filter(pk=note.pk).update(next_attempt_at=None)
            outbox.send(note.pk)
        note.refresh_from_db()
        assert (note.status, note.attempts) == ("failed", 5) and "SMTP down" in note.last_error

    def test_send_due_delivers(self):
        outbox.enqueue(
            "booking_released", to_email="a@example.com", context={"lesson": {"when": "Tue"}, "book_url": "https://x"}
        )
        assert outbox.send_due() == (1, 0)
        assert mail.outbox[0].to == ["a@example.com"]
        assert Notification.objects.get().status == "sent"

    def test_scheduled_jobs_command_runs(self):
        call_command("run_scheduled_jobs", verbosity=0)


def test_family_includes_adult_and_active_parents(world, make_user):
    adult = make_user("teen@example.com", role=User.Role.STUDENT)
    world["kid"].user = adult
    world["kid"].save()
    gone = make_user("gone@example.com", role=User.Role.PARENT, is_active=False)
    ParentStudent.objects.create(parent=gone, student=world["kid"])
    assert {u.email for u in family(world["kid"])} == {"teen@example.com", "mum@example.com"}


class BrokenBackend:
    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, messages):
        raise ConnectionError("SMTP down")


def test_every_email_kind_renders_and_sends(world, make_user, monkeypatch, settings, client):
    """Drive every event once, then send the whole outbox: no template may fail."""
    settings.PAYSTACK_SECRET_KEY = "sk_test_unit"
    sent = {}

    def init(**kw):
        sent[kw["reference"]] = kw
        return {"authorization_url": "https://checkout.paystack.com/x"}

    monkeypatch.setattr(paystack, "initialize", init)
    monkeypatch.setattr(
        paystack,
        "verify",
        lambda ref: {"status": "success", "amount": sent[ref]["amount_subunits"], "currency": "GHS", "id": 1},
    )
    make_user("owner@example.com", role=User.Role.ADMIN)
    package = Package.objects.create(name="4", lesson_type=world["lesson"], lesson_count=4, price=600)
    purchase = PackagePurchase.objects.create(user=world["parent"], package=package)
    credits.activate(purchase)

    by_credit = book(world, method="package_credit", purchase=purchase, hour=16)  # confirmed + studio new
    online = book(world, hour=18)  # reserved
    payment = start_booking_checkout(user=world["parent"], booking=online, callback_url="https://x/cb")
    confirm(payment.reference)  # receipt
    services.reschedule(user=world["parent"], booking=by_credit, new_start=at(next_tuesday(), 17))  # moved x2
    services.cancel(user=world["parent"], booking=online)  # cancelled x2 + refund request
    complete_refund(Refund.objects.get())  # refund processed
    held = services.book(
        user=world["parent"],
        student=world["kid"],
        lesson_type=world["lesson"],
        start=at(next_tuesday() + timedelta(weeks=1), 16),
        method="paystack",
    )
    Booking.objects.filter(pk=held.pk).update(hold_expires_at=datetime.now(UTC) - timedelta(minutes=1))
    services.release_expired_holds()  # released
    Booking.objects.filter(pk=by_credit.pk).update(
        start_at=datetime.now(UTC) + timedelta(hours=3), end_at=datetime.now(UTC) + timedelta(hours=4)
    )
    send_reminders()  # reminder
    client.post(
        reverse("content:contact"),
        {"name": "K", "email": "k@example.com", "subject": "Hi", "message": "A question about lessons"},
    )

    assert set(Notification.objects.values_list("kind", flat=True)) == set(outbox.SUBJECTS)
    sent_count, failed = outbox.send_due()
    assert failed == 0 and sent_count == Notification.objects.count()
    assert not Notification.objects.exclude(status="sent").exists()
