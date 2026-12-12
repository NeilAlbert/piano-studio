"""Payments against a fake Paystack: no network, no real money."""

import hashlib
import hmac
import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.test import override_settings
from django.urls import reverse

from accounts.models import User
from billing import paystack
from billing.models import PackagePurchase, Payment, Refund
from billing.payments import (
    PaymentError,
    complete_refund,
    confirm,
    send_refund,
    start_booking_checkout,
    start_package_checkout,
)
from bookings import services
from bookings.models import Booking
from catalog.models import LessonType, Package, Program
from scheduling.models import AvailabilityRule, Weekday
from scheduling.slots import studio_today
from students.models import ParentStudent, Student

pytestmark = pytest.mark.django_db

SECRET = "sk_test_unit_tests_only"
ACCRA = ZoneInfo("Africa/Accra")
CALLBACK = "https://studio.example/payments/callback/"


def at(day: date, hour: int) -> datetime:
    return datetime.combine(day, time(hour), tzinfo=ACCRA)


def next_tuesday() -> date:
    day = studio_today() + timedelta(days=3)
    while day.weekday() != Weekday.TUESDAY:
        day += timedelta(days=1)
    return day


class FakePaystack:
    """Records calls and answers like Paystack would."""

    def __init__(self):
        self.result = "success"
        self.amount_override = None
        self.currency = "GHS"
        self.initialized = {}
        self.refunds = []
        self.down = False

    def initialize(self, **kw):
        if self.down:
            raise paystack.PaystackError("down")
        self.initialized[kw["reference"]] = kw
        return {"authorization_url": f"https://checkout.paystack.com/{kw['reference']}"}

    def verify(self, reference):
        if self.down:
            raise paystack.PaystackError("down")
        sent = self.initialized[reference]
        amount = self.amount_override if self.amount_override is not None else sent["amount_subunits"]
        return {
            "status": self.result,
            "amount": amount,
            "currency": self.currency,
            "id": 987,
            "channel": "mobile_money",
        }

    def refund(self, **kw):
        if self.down:
            raise paystack.PaystackError("down")
        self.refunds.append(kw)
        return {"id": 555, "status": "pending"}


@pytest.fixture
def fake(monkeypatch, settings):
    settings.PAYSTACK_SECRET_KEY = SECRET
    fake = FakePaystack()
    monkeypatch.setattr(paystack, "initialize", fake.initialize)
    monkeypatch.setattr(paystack, "verify", fake.verify)
    monkeypatch.setattr(paystack, "refund", fake.refund)
    return fake


@pytest.fixture
def world(make_user):
    teacher = make_user("teacher@example.com", role=User.Role.INSTRUCTOR)
    AvailabilityRule.objects.create(
        instructor=teacher, day_of_week=Weekday.TUESDAY, start_time=time(16), end_time=time(20)
    )
    program = Program.objects.create(name="P", description="d")
    lesson = LessonType.objects.create(
        program=program, name="Standard 60", duration_minutes=60, price=Decimal("180.50")
    )
    parent = make_user("mum@example.com", role=User.Role.PARENT)
    kid = Student.objects.create(first_name="Kofi", last_name="M")
    ParentStudent.objects.create(parent=parent, student=kid)
    package = Package.objects.create(name="4-pack", lesson_type=lesson, lesson_count=4, price=Decimal("600"))
    return {"teacher": teacher, "lesson": lesson, "parent": parent, "kid": kid, "package": package}


def online_booking(world, hour=16, day=None):
    return services.book(
        user=world["parent"],
        student=world["kid"],
        lesson_type=world["lesson"],
        start=at(day or next_tuesday(), hour),
        method="paystack",
    )


class TestCheckout:
    def test_booking_checkout_uses_database_price(self, fake, world):
        booking = online_booking(world)
        payment = start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)
        sent = fake.initialized[payment.reference]
        assert sent["amount_subunits"] == 18050 and sent["currency"] == "GHS"
        assert sent["email"] == "mum@example.com" and sent["callback_url"] == CALLBACK
        assert payment.authorization_url.startswith("https://checkout.paystack.com/")
        assert payment.reference.startswith("BK-") and payment.booking == booking
        booking.refresh_from_db()
        assert booking.payment_status == "pending"

    def test_not_configured(self, world, settings):
        settings.PAYSTACK_SECRET_KEY = ""
        with pytest.raises(PaymentError, match="isn't available"):
            start_booking_checkout(user=world["parent"], booking=online_booking(world), callback_url=CALLBACK)

    def test_paystack_down_marks_payment_failed(self, fake, world):
        fake.down = True
        with pytest.raises(PaymentError):
            start_booking_checkout(user=world["parent"], booking=online_booking(world), callback_url=CALLBACK)
        assert Payment.objects.get().status == "failed"

    def test_only_family_can_pay(self, fake, world, make_user):
        with pytest.raises(PaymentError, match="can't pay"):
            start_booking_checkout(
                user=make_user("x@example.com", role=User.Role.PARENT),
                booking=online_booking(world),
                callback_url=CALLBACK,
            )

    def test_expired_hold_cannot_be_paid(self, fake, world):
        booking = online_booking(world)
        Booking.objects.filter(pk=booking.pk).update(hold_expires_at=datetime.now(UTC) - timedelta(minutes=1))
        booking.refresh_from_db()
        with pytest.raises(PaymentError, match="run out"):
            start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)

    def test_series_paid_in_one_payment(self, fake, world):
        series = services.book_series(
            user=world["parent"],
            student=world["kid"],
            lesson_type=world["lesson"],
            start=at(next_tuesday(), 17),
            weeks=3,
            method="paystack",
        )
        first = series.bookings.order_by("start_at").first()
        payment = start_booking_checkout(user=world["parent"], booking=first, callback_url=CALLBACK)
        assert payment.series == series and payment.amount == Decimal("541.50")
        confirm(payment.reference)
        assert set(series.bookings.values_list("status", "payment_status")) == {("confirmed", "paid")}

    def test_package_checkout(self, fake, world):
        payment = start_package_checkout(user=world["parent"], package=world["package"], callback_url=CALLBACK)
        assert payment.amount == Decimal("600") and payment.package_purchase.status == "pending"


class TestConfirm:
    def test_success_confirms_lesson_once(self, fake, world):
        booking = online_booking(world)
        payment = start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)
        assert confirm(payment.reference).status == "successful"
        assert confirm(payment.reference).status == "successful"  # second call is a no-op
        booking.refresh_from_db()
        assert (booking.status, booking.payment_status, booking.hold_expires_at) == ("confirmed", "paid", None)
        payment.refresh_from_db()
        assert (payment.gateway_id, payment.channel) == ("987", "mobile_money")

    def test_package_activated_on_success(self, fake, world):
        payment = start_package_checkout(user=world["parent"], package=world["package"], callback_url=CALLBACK)
        confirm(payment.reference)
        purchase = PackagePurchase.objects.get()
        assert (purchase.status, purchase.credits_remaining) == ("active", 4)

    @pytest.mark.parametrize("amount, currency", [(100, "GHS"), (18050, "NGN")])
    def test_amount_or_currency_mismatch_is_rejected(self, fake, world, amount, currency):
        booking = online_booking(world)
        payment = start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)
        fake.amount_override, fake.currency = amount, currency
        assert confirm(payment.reference).status == "failed"
        booking.refresh_from_db()
        assert booking.status == "pending"

    @pytest.mark.parametrize("result", ["failed", "abandoned"])
    def test_failed_payment_keeps_lesson_unpaid(self, fake, world, result):
        booking = online_booking(world)
        payment = start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)
        fake.result = result
        assert confirm(payment.reference).status == result
        booking.refresh_from_db()
        assert (booking.status, booking.payment_status) == ("pending", "failed")
        # They can try again.
        fake.result = "success"
        retry = start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)
        confirm(retry.reference)
        booking.refresh_from_db()
        assert booking.status == "confirmed"

    def test_still_processing(self, fake, world):
        payment = start_booking_checkout(user=world["parent"], booking=online_booking(world), callback_url=CALLBACK)
        fake.result = "ongoing"
        assert confirm(payment.reference).status == "pending"

    def test_unknown_reference(self, fake):
        assert confirm("BK-NOPE") is None

    def test_late_payment_revives_lesson_if_slot_still_free(self, fake, world):
        booking = online_booking(world)
        payment = start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)
        Booking.objects.filter(pk=booking.pk).update(hold_expires_at=datetime.now(UTC) - timedelta(minutes=1))
        services.release_expired_holds()
        confirm(payment.reference)
        booking.refresh_from_db()
        assert (booking.status, booking.payment_status) == ("confirmed", "paid")
        assert not Refund.objects.exists()

    def test_late_payment_for_taken_slot_requests_refund(self, fake, world, make_user):
        booking = online_booking(world)
        payment = start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)
        Booking.objects.filter(pk=booking.pk).update(hold_expires_at=datetime.now(UTC) - timedelta(minutes=1))
        services.book(
            user=world["teacher"],
            student=world["kid"],
            lesson_type=world["lesson"],
            start=booking.start_at,
            method="at_studio",
        )
        confirm(payment.reference)
        booking.refresh_from_db()
        assert (booking.status, booking.payment_status) == ("cancelled", "paid")
        refund = Refund.objects.get()
        assert (refund.amount, refund.status, refund.booking) == (Decimal("180.50"), "requested", booking)
        assert "released" in refund.reason


class TestRefunds:
    def paid_booking(self, fake, world):
        booking = online_booking(world)
        payment = start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)
        confirm(payment.reference)
        booking.refresh_from_db()
        return booking, payment

    def test_cancel_paid_lesson_requests_refund_but_sends_nothing(self, fake, world):
        booking, payment = self.paid_booking(fake, world)
        services.cancel(user=world["parent"], booking=booking)
        refund = Refund.objects.get()
        assert (refund.payment, refund.amount, refund.status) == (payment, Decimal("180.50"), "requested")
        assert fake.refunds == []  # no money moves until the admin approves

    def test_admin_sends_refund_and_webhook_completes_it(self, fake, world, client):
        booking, payment = self.paid_booking(fake, world)
        services.cancel(user=world["parent"], booking=booking)
        refund = Refund.objects.get()
        send_refund(refund, world["teacher"])
        assert fake.refunds == [
            {"transaction_reference": payment.reference, "amount_subunits": 18050, "reason": "Lesson cancelled"}
        ]
        refund.refresh_from_db()
        assert (refund.status, refund.gateway_id) == ("processing", "555")
        with pytest.raises(PaymentError):
            send_refund(refund, world["teacher"])  # can't send twice
        post_webhook(
            client, {"event": "refund.processed", "data": {"id": 555, "transaction_reference": payment.reference}}
        )
        refund.refresh_from_db()
        booking.refresh_from_db()
        assert refund.status == "processed" and booking.payment_status == "refunded"

    def test_mark_refunded_by_hand(self, fake, world):
        booking, _ = self.paid_booking(fake, world)
        services.cancel(user=world["parent"], booking=booking)
        complete_refund(Refund.objects.get(), note="Cash")
        booking.refresh_from_db()
        assert booking.payment_status == "refunded"

    def test_refund_cannot_exceed_payment(self, fake, world):
        from django.core.exceptions import ValidationError

        _, payment = self.paid_booking(fake, world)
        with pytest.raises(ValidationError):
            Refund(payment=payment, amount=Decimal("200"), reason="x").full_clean()


def post_webhook(client, body: dict, secret: str = SECRET):
    raw = json.dumps(body).encode()
    signature = hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()
    return client.post(
        reverse("billing:webhook"), data=raw, content_type="application/json", HTTP_X_PAYSTACK_SIGNATURE=signature
    )


class TestWebhook:
    def test_charge_success_confirms_after_reverifying(self, fake, world, client):
        booking = online_booking(world)
        payment = start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)
        response = post_webhook(client, {"event": "charge.success", "data": {"reference": payment.reference}})
        assert response.status_code == 200
        booking.refresh_from_db()
        assert booking.status == "confirmed"
        assert (
            post_webhook(client, {"event": "charge.success", "data": {"reference": payment.reference}}).status_code
            == 200
        )

    def test_body_alone_is_not_trusted(self, fake, world, client):
        booking = online_booking(world)
        payment = start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)
        fake.result = "abandoned"  # Paystack's API says it didn't go through, whatever the webhook body claims
        post_webhook(client, {"event": "charge.success", "data": {"reference": payment.reference, "status": "success"}})
        booking.refresh_from_db()
        assert booking.status == "pending"

    def test_bad_signature_rejected(self, fake, world, client):
        payment = start_booking_checkout(user=world["parent"], booking=online_booking(world), callback_url=CALLBACK)
        response = post_webhook(
            client, {"event": "charge.success", "data": {"reference": payment.reference}}, secret="wrong"
        )
        assert response.status_code == 401
        payment.refresh_from_db()
        assert payment.status == "pending"

    def test_paystack_unreachable_asks_for_retry(self, fake, world, client):
        payment = start_booking_checkout(user=world["parent"], booking=online_booking(world), callback_url=CALLBACK)
        fake.down = True
        response = post_webhook(client, {"event": "charge.success", "data": {"reference": payment.reference}})
        assert response.status_code == 500

    def test_other_events_ignored_and_get_not_allowed(self, fake, client):
        assert post_webhook(client, {"event": "transfer.success", "data": {}}).status_code == 200
        assert client.get(reverse("billing:webhook")).status_code == 405


class TestPages:
    def test_pay_button_redirects_to_paystack(self, fake, world, client):
        booking = online_booking(world)
        client.force_login(world["parent"])
        assert b"Pay" in client.get(reverse("bookings:detail", args=[booking.pk])).content
        response = client.post(reverse("billing:pay_booking", args=[booking.pk]))
        assert response.status_code == 302 and response["Location"].startswith("https://checkout.paystack.com/")
        sent = next(iter(fake.initialized.values()))
        assert sent["callback_url"] == "http://testserver/payments/callback/"

    def test_callback_confirms_and_shows_receipt(self, fake, world, client):
        booking = online_booking(world)
        payment = start_booking_checkout(user=world["parent"], booking=booking, callback_url=CALLBACK)
        client.force_login(world["parent"])
        response = client.get(reverse("billing:callback"), {"reference": payment.reference})
        assert response["Location"] == reverse("billing:receipt", args=[payment.reference])
        receipt = client.get(response["Location"]).content.decode()
        assert payment.reference in receipt and "GH₵ 180.50" in receipt
        assert payment.reference in client.get(reverse("billing:history")).content.decode()

    def test_callback_for_someone_else_reveals_nothing(self, fake, world, client, make_user):
        payment = start_booking_checkout(user=world["parent"], booking=online_booking(world), callback_url=CALLBACK)
        client.force_login(make_user("x@example.com", role=User.Role.PARENT))
        response = client.get(reverse("billing:callback"), {"reference": payment.reference})
        assert response.status_code == 200 and payment.reference.encode() not in response.content
        assert client.get(reverse("billing:receipt", args=[payment.reference])).status_code == 404

    def test_buy_package_flow(self, fake, world, client):
        client.force_login(world["parent"])
        page = client.get(reverse("billing:packages")).content.decode()
        assert "Buy for GH₵ 600.00" in page
        response = client.post(reverse("billing:buy_package", args=[world["package"].pk]))
        assert response["Location"].startswith("https://checkout.paystack.com/PK-")
        reference = next(iter(fake.initialized))
        client.get(reverse("billing:callback"), {"reference": reference})
        assert "4</strong> of 4 credits left" in client.get(reverse("billing:packages")).content.decode()

    @override_settings(PAYSTACK_SECRET_KEY="")
    def test_packages_page_without_paystack(self, world, client):
        client.force_login(world["parent"])
        html = client.get(reverse("billing:packages")).content.decode()
        assert "Online payment isn" in html and "Buy for" not in html


def test_signature_check_needs_key(settings):
    settings.PAYSTACK_SECRET_KEY = ""
    assert not paystack.signature_is_valid(b"{}", "anything")


def test_expired_hold_shown_as_released(fake, world, client):
    booking = online_booking(world)
    Booking.objects.filter(pk=booking.pk).update(hold_expires_at=datetime.now(UTC) - timedelta(minutes=1))
    client.force_login(world["parent"])
    html = client.get(reverse("bookings:detail", args=[booking.pk])).content.decode()
    assert "Payment wasn" in html and "Pay GH" not in html
