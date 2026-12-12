import json
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from accounts.models import User
from accounts.permissions import role_required
from catalog.models import Package
from core.ratelimit import allow
from students.access import is_staff_role

from . import paystack
from .models import PackagePurchase, Payment
from .payments import PaymentError, confirm, handle_refund_event, start_booking_checkout, start_package_checkout

logger = logging.getLogger(__name__)
members = role_required(User.Role.STUDENT, User.Role.PARENT)


def _callback_url(request) -> str:
    return request.build_absolute_uri(reverse("billing:callback"))


@members
def my_packages(request):
    purchases = (
        PackagePurchase.objects.filter(user=request.user)
        .exclude(status=PackagePurchase.Status.PENDING)
        .select_related("package__lesson_type")
        .prefetch_related("ledger")
    )
    available = Package.objects.active().filter(lesson_type__active=True).select_related("lesson_type")
    return render(
        request,
        "billing/packages.html",
        {"purchases": purchases, "available": available, "now": timezone.now(), "online": paystack.is_configured()},
    )


@members
@require_POST
def buy_package(request, pk):
    package = get_object_or_404(Package.objects.active(), pk=pk)
    if not allow(request, f"pay:{request.user.pk}", 10, 600):
        messages.error(request, "Too many payment attempts. Please wait a few minutes.")
        return redirect("billing:packages")
    try:
        payment = start_package_checkout(user=request.user, package=package, callback_url=_callback_url(request))
    except PaymentError as exc:
        messages.error(request, str(exc))
        return redirect("billing:packages")
    return redirect(payment.authorization_url)


@login_required
@require_POST
def pay_booking(request, pk):
    from bookings.models import Booking

    booking = get_object_or_404(Booking, pk=pk)
    if not allow(request, f"pay:{request.user.pk}", 10, 600):
        messages.error(request, "Too many payment attempts. Please wait a few minutes.")
        return redirect("bookings:detail", pk=pk)
    try:
        payment = start_booking_checkout(user=request.user, booking=booking, callback_url=_callback_url(request))
    except PaymentError as exc:
        messages.error(request, str(exc))
        return redirect("bookings:detail", pk=pk)
    return redirect(payment.authorization_url)


@require_GET
def callback(request):
    """Paystack sends the payer back here. We check with Paystack's API before believing anything."""
    reference = request.GET.get("reference") or request.GET.get("trxref") or ""
    try:
        payment = confirm(reference[:64]) if reference else None
    except paystack.PaystackError:
        logger.exception("payment check failed on callback")
        payment = Payment.objects.filter(reference=reference[:64]).first()
        messages.warning(
            request, "We couldn't confirm your payment just yet. It will update automatically within a few minutes."
        )
    owner = payment is not None and request.user.is_authenticated and payment.user_id == request.user.pk
    if payment is None or not owner:
        return render(request, "billing/callback.html", {"payment": payment if owner else None})
    if payment.status == Payment.Status.SUCCESSFUL:
        messages.success(request, "Payment received — thank you!")
        return redirect("billing:receipt", reference=payment.reference)
    if payment.status in (Payment.Status.FAILED, Payment.Status.ABANDONED):
        messages.error(request, "The payment didn't go through. You can try again.")
    elif not messages.get_messages(request):
        messages.info(request, "Your payment is still being processed. This page will update shortly.")
    if payment.booking_id:
        return redirect("bookings:detail", pk=payment.booking_id)
    if payment.series_id:
        first = payment.series.bookings.order_by("start_at").first()
        if first:
            return redirect("bookings:detail", pk=first.pk)
    return redirect("billing:packages")


@csrf_exempt  # Paystack can't send our CSRF token; the HMAC signature authenticates it instead.
def webhook(request):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    raw = request.body
    if not paystack.signature_is_valid(raw, request.headers.get("X-Paystack-Signature", "")):
        logger.warning("paystack webhook with bad signature")
        return HttpResponse("Invalid signature", status=401)
    try:
        event = json.loads(raw)
        name = event.get("event", "")
        data = event.get("data") or {}
    except (ValueError, AttributeError):
        return HttpResponse("Bad payload", status=400)

    try:
        if name == "charge.success":
            reference = str(data.get("reference", ""))[:64]
            if not reference:
                return HttpResponse("Missing reference", status=400)
            confirm(reference)  # re-verifies with Paystack's API; the body is only a hint
        elif name in ("refund.processed", "refund.failed"):
            handle_refund_event(name, data)
    except Exception:
        logger.exception("paystack webhook processing failed")
        return JsonResponse({"ok": False}, status=500)  # Paystack retries later
    return JsonResponse({"ok": True})


def _visible_payment(request, reference) -> Payment:
    payment = get_object_or_404(
        Payment.objects.select_related("user", "booking__student", "series", "package_purchase__package"),
        reference=reference,
    )
    if payment.user_id != request.user.pk and not is_staff_role(request.user):
        raise Http404
    return payment


@login_required
def receipt(request, reference):
    payment = _visible_payment(request, reference)
    if payment.status != Payment.Status.SUCCESSFUL:
        raise Http404
    lessons = []
    if payment.booking_id:
        lessons = [payment.booking]
    elif payment.series_id:
        lessons = list(payment.series.bookings.select_related("student", "lesson_type").order_by("start_at"))
    return render(
        request,
        "billing/receipt.html",
        {"payment": payment, "lessons": lessons, "refunds": payment.refunds.all()},
    )


@login_required
def payment_history(request):
    payments = Payment.objects.filter(user=request.user).prefetch_related("refunds")[:100]
    return render(request, "billing/history.html", {"payments": payments})
