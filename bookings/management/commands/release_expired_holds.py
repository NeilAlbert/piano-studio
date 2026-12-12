from django.core.management.base import BaseCommand

from bookings.services import release_expired_holds


class Command(BaseCommand):
    help = "Cancel unpaid online bookings whose payment window has passed (run every few minutes)."

    def handle(self, *args, **options):
        count = release_expired_holds()
        self.stdout.write(f"Released {count} expired booking hold(s).")
