"""Retention: delete audit rows older than N days (default settings.AUDIT_RETENTION_DAYS).

    python manage.py purge_audit_log --older-than-days 730 --yes

Without --yes it only reports how many rows would go. This is the only code path
allowed to delete audit rows (AuditLog is append-only otherwise).
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from tenants.models import AuditLog


class Command(BaseCommand):
    help = "Delete audit log rows older than the retention period."

    def add_arguments(self, parser):
        parser.add_argument("--older-than-days", type=int, default=None)
        parser.add_argument("--yes", action="store_true", help="Actually delete (otherwise dry run)")

    def handle(self, *args, **opts):
        days = opts["older_than_days"]
        if days is None:
            days = int(getattr(settings, "AUDIT_RETENTION_DAYS", 730))
        if days < 1:
            raise CommandError("--older-than-days must be at least 1")
        cutoff = timezone.now() - timedelta(days=days)
        qs = AuditLog.objects.filter(created_at__lt=cutoff)
        count = qs.count()
        if not opts["yes"]:
            self.stdout.write(f"{count} audit rows older than {days} days (dry run; pass --yes to delete).")
            return
        qs.delete(_allow_purge=True)
        self.stdout.write(self.style.SUCCESS(f"Deleted {count} audit rows older than {days} days."))
