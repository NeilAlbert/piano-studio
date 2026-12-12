from django.core.management.base import BaseCommand

from notifications.outbox import send_due


class Command(BaseCommand):
    help = "Send queued emails that are due, retrying failed ones (run every 5 minutes)."

    def handle(self, *args, **options):
        sent, failed = send_due()
        self.stdout.write(f"Sent {sent} email(s); {failed} still failing.")
