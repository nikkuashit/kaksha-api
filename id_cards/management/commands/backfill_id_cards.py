from tenants.audit import suspend_audit
from django.core.management.base import BaseCommand

from academics.models import Student
from id_cards import services
from id_cards.models import IDCard


class Command(BaseCommand):
    help = 'Create ready_to_print ID cards for active students that have no active card (idempotent).'

    def add_arguments(self, parser):
        parser.add_argument('--org', help='Only this school (organization slug)')
        parser.add_argument('--dry-run', action='store_true')

    @suspend_audit
    def handle(self, *args, **opts):
        students = Student.all_objects.filter(status='active', organization__isnull=False)
        if opts['org']:
            students = students.filter(organization__slug=opts['org'])
        have = IDCard.all_objects.filter(status__in=IDCard.ACTIVE_STATUSES).values('student_id')
        students = students.exclude(id__in=have).order_by('organization_id', 'admission_date', 'created_at')
        created = failed = 0
        for student in students.iterator():
            if opts['dry_run']:
                created += 1
                continue
            try:
                services.issue_card(student)
                created += 1
            except Exception as exc:
                failed += 1
                self.stderr.write(f'{student.admission_number}: {exc}')
        verb = 'Would create' if opts['dry_run'] else 'Created'
        self.stdout.write(self.style.SUCCESS(f'{verb} {created} card(s); {failed} failed.'))
