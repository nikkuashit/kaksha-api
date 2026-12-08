"""Fixtures for the school-group (chain) tests.

    G1 = {g1a, g1b}, G2 = {g2a}, solo = ungrouped school.
    group_client(group, 'owner'|'viewer', slug=...) -> APIClient of a group_admin user.
"""
import itertools
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from academics.models import AcademicYear, Attendance, Grade, GradeType, Section, Student
from accounts.models import UserProfile
from tenants.models import GroupMembership, Organization, SchoolGroup
from tests.bugfix.conftest import PASSWORD, anon_client, make_client, org_a, org_b  # noqa: F401

User = get_user_model()
_n = itertools.count(1)


def _org(slug, name, group=None):
    return Organization.objects.create(name=name, slug=slug, email=f'{slug}@example.com', city='Korba', group=group)


@pytest.fixture
def g1(db):
    return SchoolGroup.objects.create(name='Chain One', slug='chain-one')


@pytest.fixture
def g2(db):
    return SchoolGroup.objects.create(name='Chain Two', slug='chain-two')


@pytest.fixture
def g1a(g1):
    return _org('g1a', 'G1 School A', g1)


@pytest.fixture
def g1b(g1):
    return _org('g1b', 'G1 School B', g1)


@pytest.fixture
def g2a(g2):
    return _org('g2a', 'G2 School A', g2)


@pytest.fixture
def solo(db):
    return _org('solo', 'Solo School')


@pytest.fixture
def make_group_user(db):
    def _make(group=None, role='owner', *, is_active=True, username=None):
        n = next(_n)
        user = User.objects.create_user(username=username or f'ga-{n}', password=PASSWORD,
                                        email=f'ga{n}@example.com', first_name='Gina', last_name=f'Admin{n}')
        profile = UserProfile(user=user, role='group_admin', organization=None)
        profile._skip_student_signal = True
        profile._skip_parent_signal = True
        profile.save()
        if group is not None:
            GroupMembership.objects.create(user=user, group=group, role=role, is_active=is_active)
        return user
    return _make


def client_for(user, slug=None):
    client = APIClient()
    token = RefreshToken.for_user(user).access_token
    creds = {'HTTP_AUTHORIZATION': f'Bearer {token}'}
    if slug:
        creds['HTTP_X_ORG_SLUG'] = slug
    client.credentials(**creds)
    client.user = user
    return client


@pytest.fixture
def group_client(make_group_user):
    def _make(group, role='owner', slug=None, **kw):
        return client_for(make_group_user(group, role, **kw), slug)
    return _make


@pytest.fixture
def super_client(make_client, org_a):
    c = make_client(org_a, 'super_admin')
    c.credentials(HTTP_AUTHORIZATION=c._credentials['HTTP_AUTHORIZATION'])  # no school selected
    return c


def seed_school(org, n_students=3, paid=Decimal('0'), fee='1000.00', absent=1, mark_today=True):
    """Current year, one grade/section, `n_students` active students each owed `fee` (paid `paid`),
    attendance marked today (first `absent` students absent)."""
    from fees.models import FeeStructure, FeeType, StudentFee
    today = date.today()
    ay = AcademicYear.objects.create(
        organization=org, name=f'AY-{org.slug}', start_date=date(today.year - 1, 4, 1),
        end_date=date(today.year + 1, 3, 31), status='active', is_current=True)
    gt = GradeType.objects.create(organization=org, number=5, name='Class 5', short_name='5', category='primary')
    grade = Grade.objects.create(grade_type=gt, number=5, name='Class 5', academic_year=ay)
    section = Section.objects.create(grade=grade, name='A', academic_year=ay)
    ft = FeeType.objects.create(organization=org, name='Tuition', code='TUI')
    fs = FeeStructure.objects.create(fee_type=ft, academic_year=ay, grade=grade, amount=Decimal(fee))
    students = []
    for i in range(n_students):
        s = Student.objects.create(
            organization=org, admission_number=f'{org.slug}-{i}', first_name=f'Stu{i}', last_name='Test',
            date_of_birth='2015-01-01', gender='male', address_line1='x', city='Korba', state='CG',
            postal_code='495677', admission_date='2020-04-01', current_section=section,
            academic_year=ay, status='active', phone='9990001111', email=f's{i}@example.com')
        StudentFee.objects.create(
            student=s, fee_structure=fs, academic_year=ay, amount=Decimal(fee), final_amount=Decimal(fee),
            paid_amount=Decimal(paid), balance=Decimal(fee) - Decimal(paid),
            status='paid' if Decimal(paid) >= Decimal(fee) else ('partial' if paid else 'pending'),
            due_date=today + timedelta(days=10))
        if mark_today:
            Attendance.objects.create(student=s, section=section, academic_year=ay, date=today,
                                      status='absent' if i < absent else 'present')
        students.append(s)
    return ay, section, students
