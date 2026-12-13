"""
Close resolved tickets the creator did not confirm in time, and clean old idempotency keys.
Run it every hour (cron / scheduler container):

    python manage.py close_resolved_tickets
"""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.tickets.models import IdempotencyRecord
from apps.tickets.services import auto_close_resolved


class Command(BaseCommand):
    help = "Auto-close resolved tickets and delete expired idempotency keys."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=settings.AUTO_CLOSE_RESOLVED_AFTER_DAYS)

    def handle(self, *args, days, **options):
        now = timezone.now()
        closed = auto_close_resolved(older_than=now - timedelta(days=days))
        expired = now - timedelta(hours=settings.IDEMPOTENCY_KEY_TTL_HOURS)
        deleted, _ = IdempotencyRecord.objects.filter(created_at__lt=expired).delete()
        self.stdout.write(f"Closed {closed} tickets, removed {deleted} old idempotency keys.")
