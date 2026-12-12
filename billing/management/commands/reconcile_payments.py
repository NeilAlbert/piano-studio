from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from billing import paystack
from billing.models import Payment
from billing.payments import confirm


class Command(BaseCommand):
    help = "Re-check recent pending payments with Paystack, in case a webhook was missed (run every 15 minutes)."

    def handle(self, *args, **options):
        if not paystack.is_configured():
            self.stdout.write("Paystack is not configured; nothing to do.")
            return
        now = timezone.now()
        pending = Payment.objects.filter(
            status=Payment.Status.PENDING,
            created_at__gte=now - timedelta(days=2),
            created_at__lte=now - timedelta(minutes=5),
        )
        checked = confirmed = 0
        for payment in pending:
            checked += 1
            try:
                if confirm(payment.reference).status == Payment.Status.SUCCESSFUL:
                    confirmed += 1
            except paystack.PaystackError as exc:
                self.stderr.write(f"{payment.reference}: {exc}")
        self.stdout.write(f"Checked {checked} pending payment(s); {confirmed} now confirmed.")
