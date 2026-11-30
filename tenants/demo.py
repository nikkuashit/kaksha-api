"""
Self-provisioning demo environment for the public "Try Interactive Demo"
flow on the signup wizard. Deliberately a SEPARATE organization from any
real school's data - visitors get an isolated, obviously-fake sandbox
("Demo Academy") rather than being able to click through a real school's
actual student records.

Idempotent: safe to call on every demo-login request. Only creates the
org/data once; subsequent calls just fetch what's already there.
"""
from datetime import date, timedelta

from django.contrib.auth.models import User

DEMO_ORG_SLUG = 'demo-academy'
DEMO_USERNAME = 'demo_viewer'


def get_or_create_demo_environment():
    """Returns (organization, user) for the demo sandbox, creating everything
    (org, school, subscription, sample academic data, the demo user) the
    first time this is called."""
    from tenants.models import Organization, School
    from tenants.provisioning import create_trial_subscription
    from accounts.models import UserProfile

    organization, created = Organization.objects.get_or_create(
        slug=DEMO_ORG_SLUG,
        defaults={'name': 'Demo Academy', 'email': 'demo@example.com'},
    )

    if created:
        School.objects.create(
            organization=organization,
            name='Demo Academy',
            email='demo@example.com',
            phone='+91-00000-00000',
            address_line1='123 Sample Street',
            city='Demo City',
            state='Demo State',
            postal_code='000000',
        )
        create_trial_subscription(organization)
        _seed_sample_data(organization)

    demo_user, user_created = User.objects.get_or_create(
        username=DEMO_USERNAME,
        defaults={
            'email': 'demo@example.com',
            'first_name': 'Demo',
            'last_name': 'Viewer',
        },
    )
    if user_created:
        demo_user.set_unusable_password()
        demo_user.save()

    UserProfile.objects.get_or_create(
        user=demo_user,
        defaults={'role': 'school_admin', 'organization': organization, 'is_demo': True},
    )

    return organization, demo_user


def _seed_sample_data(organization):
    """A small, obviously-fake dataset so the demo dashboard isn't empty -
    a couple of grades/sections and a handful of students. Kept
    intentionally small; this is a click-around preview, not a full
    seed like seed_erp_data.py."""
    from academics.models import AcademicYear, GradeType, Grade, Section, Subject, Student

    academic_year = AcademicYear.objects.create(
        organization=organization,
        name=f'{date.today().year}-{date.today().year + 1}',
        start_date=date.today(),
        end_date=date.today() + timedelta(days=300),
        is_current=True,
    )

    subjects = []
    for name, code in [('English', 'ENG'), ('Mathematics', 'MATH'), ('Science', 'SCI')]:
        subj, _ = Subject.objects.get_or_create(
            organization=organization, code=code, defaults={'name': name}
        )
        subjects.append(subj)

    grade_type, _ = GradeType.objects.get_or_create(
        organization=organization, number=5, defaults={'name': 'Class 5'}
    )
    grade = Grade.objects.create(
        grade_type=grade_type, academic_year=academic_year, number=5, name='Class 5'
    )
    grade.subjects.set(subjects)

    section_a = Section.objects.create(grade=grade, name='A', academic_year=academic_year)

    sample_students = [
        ('Aarav', 'Sharma', 'male'), ('Diya', 'Patel', 'female'),
        ('Vihaan', 'Gupta', 'male'), ('Ananya', 'Singh', 'female'),
        ('Arjun', 'Kumar', 'male'),
    ]
    for i, (first, last, gender) in enumerate(sample_students):
        Student.objects.create(
            organization=organization,
            first_name=first,
            last_name=last,
            gender=gender,
            date_of_birth=date(2015, 1, 1),
            address_line1='123 Sample Street',
            city='Demo City',
            state='Demo State',
            postal_code='000000',
            admission_date=date.today(),
            admission_number=f'DEMO{i + 1:03d}',
            current_section=section_a,
            academic_year=academic_year,
            roll_number=f'5A{i + 1:02d}',
        )
