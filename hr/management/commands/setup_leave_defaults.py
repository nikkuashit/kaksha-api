"""
Idempotent setup of default leave configuration.

Creates Casual / Sick / Earned leave types, a full-year applicable-to-all
LeavePolicy for each, removes the junk 'Test' type when it is unused by
non-draft requests, and initializes current-year balances for all active
school_staff employees of the organization.

HR models are not tenant-scoped (no organization FK); the organization is only
used to select which employees get balances.

    uv run python manage.py setup_leave_defaults
    uv run python manage.py setup_leave_defaults --year 2026 --org <uuid> --dry-run
"""
from datetime import date
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from hr.models import EmployeeProfile, LeaveBalance, LeavePolicy, LeaveRequest, LeaveType

DEFAULT_ORG = 'bfc4df56-ad33-4e6f-819f-889949ccb1d8'

LEAVE_TYPES = [
    # code, name, quota, color, order, carryforward, max_cf, requires_doc, max_consecutive, description
    ('CL', 'Casual Leave', '12', '#3B82F6', 1, 'none', None, False, 3, 'Short-notice personal leave'),
    ('SL', 'Sick Leave', '10', '#EF4444', 2, 'none', None, False, None, 'Leave for illness or medical appointments'),
    ('EL', 'Earned Leave', '15', '#10B981', 3, 'partial', '30', False, None, 'Privilege / earned leave, partly carried forward'),
]


class Command(BaseCommand):
    help = 'Create default leave types/policies, remove unused Test type, initialize balances.'

    def add_arguments(self, parser):
        parser.add_argument('--year', type=int, default=date.today().year)
        parser.add_argument('--org', default=DEFAULT_ORG, help='Organization UUID of staff to initialize')
        parser.add_argument('--dry-run', action='store_true')

    @transaction.atomic
    def handle(self, *args, **opts):
        year = opts['year']
        self.stdout.write(f'Setting up leave defaults for {year} (org {opts["org"]})')

        policies = []
        for code, name, quota, color, order, cf, max_cf, doc, max_consec, desc in LEAVE_TYPES:
            lt, created = LeaveType.objects.get_or_create(
                code=code,
                defaults=dict(
                    name=name, description=desc, color=color, display_order=order,
                    requires_document=doc, max_consecutive_days=max_consec,
                    is_paid=True, is_applyable=True, is_active=True,
                ),
            )
            self.stdout.write(f'  LeaveType {code}: {"created" if created else "exists"}')
            policy, pcreated = LeavePolicy.objects.get_or_create(
                leave_type=lt, name=f'{name} Policy', effective_from=date(year, 1, 1),
                defaults=dict(
                    applicable_to_all=True, annual_quota=Decimal(quota),
                    proration_method='none', accrual_type='yearly',
                    carryforward_type=cf,
                    max_carryforward_days=Decimal(max_cf) if max_cf else None,
                    effective_to=date(year, 12, 31), is_active=True,
                ),
            )
            self.stdout.write(f'  LeavePolicy {policy.name}: {"created" if pcreated else "exists"}')
            policies.append(policy)

        self._remove_test_type()

        created = 0
        employees = EmployeeProfile.objects.filter(
            employment_status='active',
            user__is_active=True,
            user__profile__role='school_staff',
            user__profile__organization_id=opts['org'],
        ).select_related('user')
        for emp in employees:
            for policy in policies:
                if not policy.is_applicable_to(emp):
                    continue
                _, c = LeaveBalance.objects.get_or_create(
                    employee=emp, leave_type=policy.leave_type, year=year,
                    defaults=dict(
                        annual_quota=policy.calculate_prorated_quota(emp.joining_date, year),
                    ),
                )
                created += int(c)
        self.stdout.write(f'  Balances created: {created} (employees: {employees.count()})')

        if opts['dry_run']:
            transaction.set_rollback(True)
            self.stdout.write('Dry run - rolled back.')

    def _remove_test_type(self):
        test = LeaveType.objects.filter(code='TEST', name='Test').first()
        if not test:
            return
        if test.requests.exclude(status='draft').exists():
            self.stdout.write('  Test type used by non-draft requests - kept')
            return
        if test.balances.filter(used__gt=0).exists() or test.balances.filter(pending__gt=0).exists():
            self.stdout.write('  Test type has non-zero balances - deactivating instead')
            test.is_active = False
            test.save()
            return
        n = LeaveRequest.objects.filter(leave_type=test, status='draft').delete()[0]
        test.delete()  # cascades its policies and (zero) balances
        self.stdout.write(f'  Removed Test type ({n} draft rows deleted)')
