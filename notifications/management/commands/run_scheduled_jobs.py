from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run every recurring job once. Schedule this every 5 minutes (one cron job is enough)."

    JOBS = ["release_expired_holds", "reconcile_payments", "send_reminders", "process_notifications"]

    def handle(self, *args, **options):
        for job in self.JOBS:
            try:
                call_command(job, stdout=self.stdout, stderr=self.stderr)
            except Exception as exc:  # one failing job mustn't stop the others
                self.stderr.write(f"{job} failed: {exc}")
