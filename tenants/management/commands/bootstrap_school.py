"""
Create a school (and its first admin) on a server that has no school yet.

    python manage.py bootstrap_school --name "Sunrise Public School" \
        --slug sunrise --admin-username sunrise-admin \
        --admin-email principal@sunrise.example --phone 9876543210 \
        --students-estimate 450 --grades 1-10 --sections A,B --attendance-mode daily

Reuses the public-signup service code (SignupSerializer: Organization +
School + trial Subscription + admin User/UserProfile), then adds what signup
leaves to the first login: SchoolSettings and the current academic year.
The admin gets a random one-time password (printed once, never a default)
and must change it at first login.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


from tenants.provisioning import (  # noqa: E402,F401  (re-exported: other code/tests import them from here)
    create_school_with_admin, current_year_bounds, ensure_grades, ensure_year_and_settings,
    generate_password,
)


def _parse_grades(value):
    try:
        lo, hi = (int(x) for x in value.split('-'))
    except ValueError:
        raise CommandError('--grades must look like 1-10')
    if not (1 <= lo <= hi <= 12):
        raise CommandError('--grades must be within 1-12, for example 1-10')
    return range(lo, hi + 1)


class Command(BaseCommand):
    help = 'Create the first school and its admin (one-time random password).'

    def add_arguments(self, parser):
        parser.add_argument('--name', required=True, help='School name')
        parser.add_argument('--slug', required=True, help='Subdomain/slug, lowercase, e.g. sunrise')
        parser.add_argument('--admin-username', required=True)
        parser.add_argument('--admin-email', required=True)
        parser.add_argument('--phone', default='')
        parser.add_argument('--students-estimate', type=int, default=None)
        parser.add_argument('--city', default='')
        parser.add_argument('--state', default='')
        parser.add_argument('--grades', default='', help='Optional skeleton, e.g. 1-10')
        parser.add_argument('--sections', default='', help='Optional sections per grade, e.g. A,B (needs --grades)')
        parser.add_argument('--attendance-mode', choices=['daily', 'period'], default='daily',
                            help='Attendance style: once a day (default) or period by period. '
                                 'The school admin can change it later.')
        parser.add_argument('--reuse', action='store_true',
                            help='If the slug exists, fill in anything missing instead of refusing. '
                                 'Never resets an existing admin password.')

    def handle(self, *args, **o):
        from accounts.models import UserProfile
        from tenants.models import Organization
        from rest_framework import serializers as drf

        slug = o['slug']
        grades = _parse_grades(o['grades']) if o['grades'] else None
        sections = [s.strip().upper() for s in o['sections'].split(',') if s.strip()]
        if sections and not grades:
            raise CommandError('--sections needs --grades')

        existing = Organization.objects.filter(slug__iexact=slug).first()
        password = None
        with transaction.atomic():
            if existing:
                if not o['reuse']:
                    raise CommandError(
                        f'A school with slug "{slug}" already exists. Nothing was changed '
                        '(use --reuse to fill in missing parts).')
                org = existing
                self.stdout.write(f'Reusing existing school "{org.name}".')
            else:
                try:
                    created = create_school_with_admin(
                        name=o['name'], slug=slug, admin_username=o['admin_username'],
                        admin_email=o['admin_email'], phone=o['phone'], city=o['city'], state=o['state'],
                        attendance_mode=o['attendance_mode'], students_estimate=o['students_estimate'])
                except drf.ValidationError as e:
                    raise CommandError(f'Invalid input: {e.detail}')
                org, password = created['organization'], created['password']

            if existing:
                # --reuse: make sure the admin account exists, without touching a password.
                from django.contrib.auth import get_user_model
                User = get_user_model()
                user = User.objects.filter(username=o['admin_username']).first()
                if user is None:
                    password = generate_password()
                    user = User.objects.create_user(
                        username=o['admin_username'], email=o['admin_email'], password=password)
                    UserProfile.objects.create(user=user, role='school_admin', organization=org,
                                               phone=o['phone'], must_change_password=True)
                else:
                    prof = UserProfile.objects.filter(user=user).first()
                    if prof is None or prof.organization_id != org.id or prof.role != 'school_admin':
                        raise CommandError(
                            f'User "{o["admin_username"]}" exists but is not the school_admin of "{slug}".')

            from tenants.provisioning import create_attendance_settings
            from academics.models import AttendanceSettings
            if existing and AttendanceSettings.all_objects.filter(organization=org).exists():
                pass  # --reuse never changes a mode the school already chose
            else:
                create_attendance_settings(org, o['attendance_mode'])
            year = self._ensure_year_and_settings(org, o)
            if grades:
                n = self._ensure_grades(org, year, grades, sections)
                self.stdout.write(f'Grades/sections skeleton ready ({n} new grades).')

        self.stdout.write(self.style.SUCCESS(f'School ready: {org.name} (slug: {org.slug}), year {year.name}.'))
        if password:
            self.stdout.write('')
            self.stdout.write(f'  Admin username : {o["admin_username"]}')
            self.stdout.write(f'  One-time password: {password}')
            self.stdout.write('  Shown ONCE. The admin must change it at first login. Pass it on privately.')
        else:
            self.stdout.write('Admin account already existed; its password was not changed or shown.')

    def _ensure_year_and_settings(self, org, o):
        return ensure_year_and_settings(org)

    def _ensure_grades(self, org, year, grades, sections):
        return ensure_grades(org, year, grades, sections)
