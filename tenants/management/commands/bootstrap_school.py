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
import secrets
import string
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


def generate_password(length=16):
    """Random, no look-alike characters, always mixed case + digit + symbol."""
    letters = 'abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ'
    digits = '23456789'
    symbols = '!@#%*-_+='
    pool = letters + digits + symbols
    while True:
        pw = ''.join(secrets.choice(pool) for _ in range(length))
        if (any(c in letters.lower() for c in pw) and any(c in letters.upper() for c in pw)
                and any(c in digits for c in pw) and any(c in symbols for c in pw)):
            return pw


def current_year_bounds(today=None):
    """Indian academic year: 1 April to 31 March."""
    today = today or date.today()
    start = today.year if today.month >= 4 else today.year - 1
    return f'{start}-{str(start + 1)[-2:]}', date(start, 4, 1), date(start + 1, 3, 31)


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
        from tenants.serializers import SignupSerializer, _validate_new_slug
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
                password = generate_password()
                ser = SignupSerializer(data={
                    'first_name': 'School', 'last_name': 'Admin',
                    'email': o['admin_email'], 'username': o['admin_username'],
                    'password': password,
                    'organization_name': o['name'], 'slug': slug, 'school_name': o['name'],
                    'address_line1': 'To be updated', 'city': o['city'] or 'To be updated',
                    'state': o['state'] or 'To be updated', 'postal_code': '000000',
                    'attendance_mode': o['attendance_mode'],
                })
                try:
                    ser.is_valid(raise_exception=True)
                except drf.ValidationError as e:
                    raise CommandError(f'Invalid input: {e.detail}')
                org = ser.save()['organization']
                profile = UserProfile.objects.get(user__username=o['admin_username'])
                profile.must_change_password = True
                profile.phone = o['phone']
                profile.save(update_fields=['must_change_password', 'phone', 'updated_at'])
                org.phone = o['phone']
                if o['students_estimate'] is not None:
                    org.settings = {**org.settings, 'students_estimate': o['students_estimate']}
                org.save()
                org.school.phone = o['phone']
                org.school.save(update_fields=['phone'])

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
        from academics.models import AcademicYear, SchoolSettings
        name, start, end = current_year_bounds()
        year = AcademicYear.all_objects.filter(organization=org, name=name).first()
        if year is None:
            year = AcademicYear.all_objects.create(
                organization=org, name=name, start_date=start, end_date=end,
                status='active', is_current=True)
        settings_obj = SchoolSettings.all_objects.filter(organization=org).first()
        if settings_obj is None:
            prefix = ''.join(c for c in org.slug.upper() if c.isalpha())[:3] or 'SCH'
            SchoolSettings.all_objects.create(
                organization=org, school_name=org.name, email=org.email, phone=org.phone,
                admission_number_prefix=prefix, current_academic_year=year)
        elif settings_obj.current_academic_year_id is None:
            settings_obj.current_academic_year = year
            settings_obj.save(update_fields=['current_academic_year'])
        return year

    def _ensure_grades(self, org, year, grades, sections):
        from academics.models import Grade, GradeType, Section
        created = 0
        for n in grades:
            gt, _ = GradeType.all_objects.get_or_create(
                organization=org, number=n,
                defaults={'name': f'Class {n}', 'short_name': str(n)})
            grade = Grade.objects.filter(academic_year=year, number=n).first()
            if grade is None:
                grade = Grade.objects.create(grade_type=gt, academic_year=year, number=n, name=f'Class {n}')
                created += 1
            for s in sections:
                Section.objects.get_or_create(grade=grade, name=s, academic_year=year)
        return created
