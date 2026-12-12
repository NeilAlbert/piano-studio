from django.core.management.base import BaseCommand

from notifications.reminders import send_reminders


class Command(BaseCommand):
    help = "Email a reminder for confirmed lessons starting soon (run every 15 minutes)."

    def handle(self, *args, **options):
        self.stdout.write(f"Queued {send_reminders()} lesson reminder(s).")
