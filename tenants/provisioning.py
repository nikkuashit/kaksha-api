"""
Shared tenant-provisioning helpers, used by both the super_admin-only
Organization onboarding flow (tenants/serializers.py
OrganizationCreateSerializer) and the public self-serve signup flow
(tenants/serializers.py SignupSerializer).
"""
import secrets
from datetime import date, timedelta

from django.db import transaction

from .models import SubscriptionPlan, Subscription
from .features import DEFAULT_FEATURES


def create_trial_subscription(organization, plan_slug=None, notification_tier=None):
    """
    Attach a 30-day trial subscription to `organization`. Defaults to the
    standard plan (all add-on modules enabled) unless `plan_slug` names an
    existing plan. Real per-student pricing (tenants/pricing.py) is
    independent of the plan's nominal `price` field - no payment gateway
    is integrated yet, so nothing is actually charged regardless of plan.
    """
    plan = None
    if plan_slug:
        plan = SubscriptionPlan.objects.filter(slug=plan_slug, is_active=True).first()

    if plan is None:
        plan, _ = SubscriptionPlan.objects.get_or_create(
            slug='standard-trial',
            defaults={
                'name': 'Standard (Trial)',
                'price': 0,
                'billing_period': 'monthly',
                'features': DEFAULT_FEATURES,
            }
        )

    today = date.today()
    return Subscription.objects.create(
        organization=organization,
        plan=plan,
        status='trial',
        trial_start_date=today,
        trial_end_date=today + timedelta(days=30),
        start_date=today,
        end_date=today + timedelta(days=30),
        notification_tier=notification_tier,
    )


def create_attendance_settings(organization, mode='daily'):
    """The school's AttendanceSettings row with its chosen mode ('daily' | 'period'); idempotent."""
    from academics.models import AttendanceSettings
    row, created = AttendanceSettings.all_objects.get_or_create(
        organization=organization, defaults={'mode': mode})
    if not created and row.mode != mode:
        row.mode = mode
        row.save(update_fields=['mode', 'updated_at'])
    return row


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


def ensure_year_and_settings(org):
    """The current academic year and the school's SchoolSettings row (idempotent)."""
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


def ensure_grades(org, year, grades, sections=()):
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


def create_school_with_admin(*, name, slug, admin_username, admin_email, phone='', email='',
                             city='', state='', attendance_mode='daily', students_estimate=None,
                             group=None, password=None):
    """THE new-school path shared by `bootstrap_school` and the group "add a school" endpoint.

    Runs SignupSerializer (Organization + School + trial Subscription + AttendanceSettings +
    school_admin user) with a random one-time password, forces a password change at first
    login, then adds SchoolSettings and the current academic year. Runs in the caller's
    transaction (atomic here too, so it is all-or-nothing on its own).

    Returns {'organization', 'user', 'password'}. Raises rest_framework ValidationError when
    the slug/username/email are not acceptable (same rules as public signup).
    """
    from accounts.models import UserProfile
    from .serializers import SignupSerializer

    password = password or generate_password()
    ser = SignupSerializer(data={
        'first_name': 'School', 'last_name': 'Admin',
        'email': admin_email, 'username': admin_username, 'password': password,
        'organization_name': name, 'slug': slug, 'school_name': name,
        'address_line1': 'To be updated', 'city': city or 'To be updated',
        'state': state or 'To be updated', 'postal_code': '000000',
        'attendance_mode': attendance_mode,
    })
    ser.is_valid(raise_exception=True)
    with transaction.atomic():
        result = ser.save()
        org, user = result['organization'], result['user']
        profile = UserProfile.objects.get(user=user)
        profile.must_change_password = True
        profile.phone = phone
        profile.save(update_fields=['must_change_password', 'phone', 'updated_at'])
        org.phone = phone
        if email:
            org.email = email
        if students_estimate is not None:
            org.settings = {**org.settings, 'students_estimate': students_estimate}
        if group is not None:
            org.group = group
        org.save()
        org.school.phone = phone
        if email:
            org.school.email = email
        org.school.save(update_fields=['phone', 'email'])
        ensure_year_and_settings(org)
    return {'organization': org, 'user': user, 'password': password}
