"""Fixtures for the student-leave tests.

`school(org)` = one section with a class teacher, a student (Aarav) and an admin; `school.guardian(...)`
links a parent login to a child. Dates are relative to today (the API validates against today).
"""
import itertools
from datetime import timedelta

import pytest
from django.utils import timezone

from academics.models import Parent, StudentParent
from student_leave.models import StudentLeaveRequest
from tests.bugfix.acad_people_helpers import make_section, make_student
from tests.bugfix.conftest import anon_client, make_client, org_a, org_b  # noqa: F401

_n = itertools.count(1)
URL = '/student-leave/requests/'


def d(offset=0):
    """today + offset days as an ISO string"""
    return (timezone.localdate() + timedelta(days=offset)).isoformat()


def today_plus(offset=0):
    return timezone.localdate() + timedelta(days=offset)


class School:
    def __init__(self, org, mk):
        self.org, self._mk = org, mk
        self.section = make_section(org)
        self.student = make_student(org, self.section)
        self.student.first_name = 'Aarav'
        self.student.save()
        self.teacher = mk(org, 'school_staff')
        self.section.class_teacher = self.teacher.profile
        self.section.save()
        self.admin = mk(org, 'school_admin')

    def guardian(self, student=None, portal=True, end_date=None, login=True, **kw):
        n = next(_n)
        client = self._mk(self.org, 'parent') if login else None
        parent = Parent.all_objects.create(
            organization=self.org, user_profile=client.profile if client else None, first_name='Par',
            last_name=f'G{n}', relation='mother', email=f'g{n}@example.com', phone=f'97{n:08d}',
            address_line1='x', city='c', state='s', postal_code='1')
        link = StudentParent.objects.create(
            student=student or self.student, parent=parent, is_primary=True, portal_access=portal,
            end_date=end_date, **kw)
        parent.link, parent.client = link, client
        return parent

    def other_teacher(self, section=None):
        """A teacher who teaches another section (not this student's)."""
        t = self._mk(self.org, 'school_staff')
        sec = section or make_section(self.org)
        sec.class_teacher = t.profile
        sec.save()
        t.section = sec
        return t

    def leave(self, student=None, frm=1, to=None, status='pending', by=None, **kw):
        student = student or self.student
        return StudentLeaveRequest.all_objects.create(
            organization=self.org, student=student, from_date=today_plus(frm),
            to_date=today_plus(frm if to is None else to), reason_type=kw.pop('reason_type', 'sick'),
            reason=kw.pop('reason', 'Fever'), status=status, requested_by=by, **kw)


@pytest.fixture
def school(org_a, make_client):
    return School(org_a, make_client)


@pytest.fixture
def school_b(org_b, make_client):
    return School(org_b, make_client)


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')


def body(student, frm=1, to=None, **kw):
    out = {'student': str(student.pk), 'from_date': d(frm), 'to_date': d(frm if to is None else to),
           'reason_type': 'sick', 'reason': 'Fever and cough'}
    out.update(kw)
    return out


# ---- group users acting inside the school --------------------------------------------------
@pytest.fixture
def _group_for_org(org_a):
    from tenants.models import SchoolGroup
    g = SchoolGroup.objects.create(name='Chain', slug='chain-x')
    org_a.group = g
    org_a.save()
    return g


def _group_client(group, role, slug):
    from django.contrib.auth import get_user_model
    from rest_framework.test import APIClient
    from rest_framework_simplejwt.tokens import RefreshToken
    from accounts.models import UserProfile
    from tenants.models import GroupMembership
    user = get_user_model().objects.create_user(username=f'ga-{role}', password='Test@12345', email=f'{role}@x.com')
    profile = UserProfile(user=user, role='group_admin', organization=None)
    profile._skip_student_signal = True
    profile._skip_parent_signal = True
    profile.save()
    GroupMembership.objects.create(user=user, group=group, role=role, is_active=True)
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}', HTTP_X_ORG_SLUG=slug)
    return c


@pytest.fixture
def g1_setup(school, _group_for_org):
    return _group_client(_group_for_org, 'viewer', school.org.slug)


@pytest.fixture
def group_owner(school, _group_for_org):
    return _group_client(_group_for_org, 'owner', school.org.slug)
