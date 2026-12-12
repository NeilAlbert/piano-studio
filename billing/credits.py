"""Package credits: activate, redeem for a lesson, give back on cancellation.

Redeem and return must run inside the caller's transaction. Redemption is a guarded
UPDATE (``credits_remaining > 0``), so two requests racing for the last credit can't
both win, and the ledger's unique (booking, reason) makes each step safe to retry.
"""

from datetime import datetime, timedelta

from django.db.models import F, Q, QuerySet
from django.utils import timezone

from .models import CreditLedgerEntry, PackagePurchase


class CreditError(Exception):
    """User-safe message about why a credit couldn't be used."""


def _unexpired(now: datetime) -> Q:
    return Q(expires_at__isnull=True) | Q(expires_at__gt=now)


def usable_purchases(user, lesson_type=None, now: datetime | None = None) -> QuerySet[PackagePurchase]:
    now = now or timezone.now()
    qs = PackagePurchase.objects.filter(
        _unexpired(now), user=user, status=PackagePurchase.Status.ACTIVE, credits_remaining__gt=0
    ).select_related("package__lesson_type")
    if lesson_type is not None:
        qs = qs.filter(package__lesson_type=lesson_type)
    return qs.order_by(F("expires_at").asc(nulls_last=True), "pk")


def activate(purchase: PackagePurchase, now: datetime | None = None) -> bool:
    """Turn a paid purchase into credits. Only acts on a pending purchase, so it's safe to call twice."""
    now = now or timezone.now()
    package = purchase.package
    expires = now + timedelta(days=package.validity_days) if package.validity_days else None
    updated = PackagePurchase.objects.filter(pk=purchase.pk, status=PackagePurchase.Status.PENDING).update(
        status=PackagePurchase.Status.ACTIVE,
        credits_remaining=package.lesson_count,
        activated_at=now,
        expires_at=expires,
        updated_at=now,
    )
    if updated:
        CreditLedgerEntry.objects.create(purchase=purchase, change=package.lesson_count, reason="purchase")
        purchase.refresh_from_db()
    return bool(updated)


def redeem(purchase_id: int, booking, user, now: datetime | None = None) -> None:
    """Spend one credit on ``booking``. Raises CreditError if none is available for this lesson type."""
    now = now or timezone.now()
    updated = PackagePurchase.objects.filter(
        _unexpired(now),
        pk=purchase_id,
        user=user,
        status=PackagePurchase.Status.ACTIVE,
        credits_remaining__gt=0,
        package__lesson_type=booking.lesson_type,
    ).update(credits_remaining=F("credits_remaining") - 1, updated_at=now)
    if updated != 1:
        raise CreditError("No credit is available on that package for this lesson type.")
    PackagePurchase.objects.filter(pk=purchase_id, credits_remaining=0, status=PackagePurchase.Status.ACTIVE).update(
        status=PackagePurchase.Status.COMPLETED
    )
    CreditLedgerEntry.objects.create(purchase_id=purchase_id, booking=booking, change=-1, reason="lesson_redeemed")


def return_credit(booking, now: datetime | None = None) -> bool:
    """Give back the credit a cancelled lesson used. Does nothing if it was already returned."""
    now = now or timezone.now()
    if booking.package_purchase_id is None:
        return False
    if CreditLedgerEntry.objects.filter(booking=booking, reason="lesson_returned").exists():
        return False
    PackagePurchase.objects.filter(pk=booking.package_purchase_id).update(
        credits_remaining=F("credits_remaining") + 1, updated_at=now
    )
    # A used-up package becomes usable again (unless it has expired).
    PackagePurchase.objects.filter(
        _unexpired(now), pk=booking.package_purchase_id, status=PackagePurchase.Status.COMPLETED
    ).update(status=PackagePurchase.Status.ACTIVE)
    CreditLedgerEntry.objects.create(
        purchase_id=booking.package_purchase_id, booking=booking, change=1, reason="lesson_returned"
    )
    return True
