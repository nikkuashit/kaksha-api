"""
Seed a dedicated end-to-end test school with one login per role.

    E2E_ADMIN_PASSWORD=... E2E_STAFF_PASSWORD=... E2E_PARENT_PASSWORD=... \
    E2E_STUDENT_PASSWORD=... python manage.py seed_e2e_users

Creates (or tops up) the school "E2E Test School (automated tests only)"
(slug `e2e-school`, NOT the demo organization) with:

    e2e_admin    school_admin
    e2e_staff    school_staff: EmployeeProfile, class teacher of Class 5-A and
                 subject teacher of E2E Mathematics for that section
    e2e_parent   parent, linked to the student below
    e2e_student  student, with a Student record in Class 5-A

Passwords: taken from E2E_ADMIN_PASSWORD / E2E_STAFF_PASSWORD /
E2E_PARENT_PASSWORD / E2E_STUDENT_PASSWORD. For a NEW user with no env value a
random password is generated and printed once. For an EXISTING user the
password is only reset when the env var is set; otherwise it is left alone.

Idempotent: running it again changes nothing except those env-driven passwords.

Safety: refuses to run when DEBUG is False (i.e. on a production-like server)
unless --allow-production-i-know is passed, so test accounts with guessable
passwords are not created on a real deployment by accident.
"""
from tenants.audit import suspend_audit
import os
from datetime import date, timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from tenants.management.commands.bootstrap_school import current_year_bounds, generate_password

E2E_SLUG = 'e2e-school'
E2E_NAME = 'E2E Test School (automated tests only)'

# role key -> (username, UserProfile.role, first, last, password env var)
USERS = {
    'admin': ('e2e_admin', 'school_admin', 'Edith', 'Admin', 'E2E_ADMIN_PASSWORD'),
    'staff': ('e2e_staff', 'school_staff', 'Terry', 'Teacher', 'E2E_STAFF_PASSWORD'),
    'parent': ('e2e_parent', 'parent', 'Pat', 'Parent', 'E2E_PARENT_PASSWORD'),
    'student': ('e2e_student', 'student', 'Sam', 'Student', 'E2E_STUDENT_PASSWORD'),
}
EMAIL_DOMAIN = 'e2e.invalid'


class Command(BaseCommand):
    help = 'Create the e2e-school test school with one user per role (idempotent, DEBUG only).'

    def add_arguments(self, parser):
        parser.add_argument('--attendance-mode', choices=['daily', 'period'], default=None,
                            help="Attendance style of the e2e school. New school: 'daily' unless given. "
                                 "Existing school: unchanged unless given (use 'period' to test period-by-period).")
        parser.add_argument('--allow-production-i-know', action='store_true',
                            help='Run even though DEBUG is False. Never do this on a real deployment.')

    @suspend_audit
    def handle(self, *args, **o):
        if not settings.DEBUG and not o['allow_production_i_know']:
            raise CommandError(
                'Refusing to seed e2e test accounts: DEBUG is False, so this looks like a '
                'production-like server. Pass --allow-production-i-know only for a throw-away '
                'test deployment.')

        with transaction.atomic():
            org = self._ensure_school(o['attendance_mode'] or 'daily')
            if o['attendance_mode']:
                from tenants.provisioning import create_attendance_settings
                create_attendance_settings(org, o['attendance_mode'])
            year = self._ensure_year_and_settings(org)
            section, subject = self._ensure_class_and_subject(org, year)
            users, passwords = {}, {}
            for key, (username, role, first, last, env) in USERS.items():
                users[key], passwords[key] = self._ensure_user(org, key, username, role, first, last, env)
            self._ensure_employee(org, users['staff'])
            self._ensure_teaching_assignment(users['staff'], section, subject, year, users['admin'])
            student = self._ensure_student(org, users['student'], section, year)
            self._ensure_parent(org, users['parent'], student)

        self.stdout.write(self.style.SUCCESS(f'E2E school ready: {org.name} (slug: {org.slug}).'))
        for key, (username, *_rest) in USERS.items():
            pw = passwords[key]
            if pw is None:
                self.stdout.write(f'  {key:8} {username}  (password unchanged)')
            elif os.environ.get(USERS[key][4]):
                self.stdout.write(f'  {key:8} {username}  (password from {USERS[key][4]})')
            else:
                self.stdout.write(f'  {key:8} {username}  generated password: {pw}   (shown once)')

    # ------------------------------------------------------------------ school
    def _ensure_school(self, attendance_mode='daily'):
        from tenants.models import Organization
        from tenants.serializers import SignupSerializer
        from rest_framework import serializers as drf

        org = Organization.objects.filter(slug=E2E_SLUG).first()
        if org:
            from tenants.provisioning import create_attendance_settings
            from academics.models import AttendanceSettings
            if not AttendanceSettings.all_objects.filter(organization=org).exists():
                create_attendance_settings(org, 'daily')
            return org
        # Reuse the public signup path (Organization + School + trial Subscription).
        # It also creates an admin user; we use that one as e2e_admin so nothing is orphaned.
        username, _role, first, last, env = USERS['admin']
        password = os.environ.get(env) or generate_password()
        self._signup_password = password
        ser = SignupSerializer(data={
            'first_name': first, 'last_name': last, 'email': f'{username}@{EMAIL_DOMAIN}',
            'username': username, 'password': password,
            'organization_name': E2E_NAME, 'slug': E2E_SLUG, 'school_name': E2E_NAME,
            'address_line1': 'Test Road', 'city': 'Testville', 'state': 'Test State',
            'postal_code': '000000', 'attendance_mode': attendance_mode,
        })
        try:
            ser.is_valid(raise_exception=True)
        except drf.ValidationError as e:
            raise CommandError(f'Could not create the e2e school: {e.detail}')
        return ser.save()['organization']

    def _ensure_year_and_settings(self, org):
        from academics.models import AcademicYear, SchoolSettings
        name, start, end = current_year_bounds()
        year = AcademicYear.all_objects.filter(organization=org, name=name).first()
        if year is None:
            year = AcademicYear.all_objects.create(
                organization=org, name=name, start_date=start, end_date=end,
                status='active', is_current=True)
        if not SchoolSettings.all_objects.filter(organization=org).exists():
            SchoolSettings.all_objects.create(
                organization=org, school_name=org.name, email=org.email, phone=org.phone,
                admission_number_prefix='E2E', current_academic_year=year)
        return year

    def _ensure_class_and_subject(self, org, year):
        from academics.models import Grade, GradeType, Section, Subject
        gt, _ = GradeType.all_objects.get_or_create(
            organization=org, number=5, defaults={'name': 'Class 5', 'short_name': '5'})
        grade = Grade.objects.filter(academic_year=year, number=5).first() or Grade.objects.create(
            grade_type=gt, academic_year=year, number=5, name='Class 5')
        section, _ = Section.objects.get_or_create(grade=grade, name='A', academic_year=year)
        subject, _ = Subject.all_objects.get_or_create(
            organization=org, code='E2EMATH', defaults={'name': 'E2E Mathematics'})
        return section, subject

    # ------------------------------------------------------------------- users
    def _ensure_user(self, org, key, username, role, first, last, env):
        """Returns (user, password-or-None). None means an existing password was left untouched."""
        from django.contrib.auth import get_user_model
        from accounts.models import UserProfile
        User = get_user_model()

        env_pw = os.environ.get(env)
        user = User.objects.filter(username=username).first()
        password = None
        if user is None:
            password = env_pw or generate_password()
            user = User.objects.create_user(
                username=username, email=f'{username}@{EMAIL_DOMAIN}', password=password,
                first_name=first, last_name=last)
        else:
            if key == 'admin' and getattr(self, '_signup_password', None):
                password = self._signup_password
            elif env_pw:
                user.set_password(env_pw)
                user.save(update_fields=['password'])
                password = env_pw

        profile = UserProfile.objects.filter(user=user).first()
        if profile is None:
            profile = UserProfile(user=user, role=role, organization=org)
            profile._skip_student_signal = True
            profile._skip_parent_signal = True
            profile.must_change_password = False
            profile.save()
        elif profile.organization_id != org.id or profile.role != role:
            raise CommandError(
                f'User "{username}" already exists but is not the {role} of "{org.slug}". '
                'Nothing was changed for it; remove or rename that user first.')
        elif profile.must_change_password:
            profile.must_change_password = False
            profile.save(update_fields=['must_change_password', 'updated_at'])
        return user, password

    def _ensure_employee(self, org, user):
        from hr.models import Department, Designation, EmployeeProfile
        if EmployeeProfile.objects.filter(user=user).exists():
            return
        dept, _ = Department.objects.get_or_create(
            organization=org, code='E2EACAD', defaults={'name': 'E2E Academics'})
        desig, _ = Designation.objects.get_or_create(
            organization=org, code='E2ETCH', defaults={'name': 'E2E Teacher'})
        EmployeeProfile.objects.create(
            organization=org, user=user, department=dept, designation=desig,
            employee_code='E2E-EMP-001', joining_date=date.today() - timedelta(days=365))

    def _ensure_teaching_assignment(self, staff_user, section, subject, year, admin_user):
        from academics.models import ClassTeacher, Course, SubjectTeacher
        profile = staff_user.profile
        admin_profile = admin_user.profile
        if section.class_teacher_id != profile.id:
            section.class_teacher = profile
            section.save(update_fields=['class_teacher'])
        ClassTeacher.objects.get_or_create(
            section=section, teacher=profile, academic_year=year,
            defaults={'is_primary': True, 'assigned_by': admin_profile})
        SubjectTeacher.objects.get_or_create(
            section=section, subject=subject, teacher=profile, academic_year=year,
            defaults={'periods_per_week': 5, 'assigned_by': admin_profile})
        Course.objects.get_or_create(
            section=section, subject=subject, academic_year=year, defaults={'teacher': profile})

    def _ensure_student(self, org, user, section, year):
        from academics.models import Student
        student = Student.all_objects.filter(organization=org, user_profile=user.profile).first()
        if student:
            return student
        return Student.all_objects.create(
            organization=org, user_profile=user.profile, current_section=section, academic_year=year,
            admission_number='E2E-0001', roll_number='1', first_name=user.first_name,
            last_name=user.last_name, date_of_birth=date(date.today().year - 10, 1, 1),
            gender='male', address_line1='Test Road', city='Testville', state='Test State',
            postal_code='000000', admission_date=date.today() - timedelta(days=200), status='active')

    def _ensure_parent(self, org, user, student):
        from academics.models import Parent, StudentParent
        parent = Parent.all_objects.filter(organization=org, user_profile=user.profile).first()
        if parent is None:
            parent = Parent.all_objects.create(
                organization=org, user_profile=user.profile, first_name=user.first_name,
                last_name=user.last_name, relation='father', email=user.email, phone='9000000000',
                address_line1='Test Road', city='Testville', state='Test State',
                postal_code='000000', is_primary_contact=True)
        StudentParent.objects.get_or_create(student=student, parent=parent, defaults={'is_primary': True})
