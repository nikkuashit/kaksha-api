"""Hook used by academics.views_guardians.build_alerts (student alert strip)."""
import datetime

from django.utils import timezone

from .models import BehaviourEntry

WINDOW_DAYS = 30


def behaviour_alert_summary(student):
    """Short, non-detailed summary or None. Counts only discipline entries of
    medium/high severity in the last 30 days; never reveals text or private notes."""
    since = timezone.localdate() - datetime.timedelta(days=WINDOW_DAYS)
    n = BehaviourEntry.all_objects.filter(
        organization_id=student.organization_id, student=student, deleted_at__isnull=True,
        entry_type='discipline', severity__in=('medium', 'high'), occurred_on__gte=since,
    ).count()
    if not n:
        return None
    return {'count': n, 'summary': f'{n} discipline incident{"s" if n != 1 else ""} in the last {WINDOW_DAYS} days'}
