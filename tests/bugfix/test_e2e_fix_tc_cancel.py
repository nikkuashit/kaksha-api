"""TC cancel restores the student, so a corrected TC can be re-issued."""
from datetime import date

import pytest

from academics.models import StudentEnrollment
from compliance.models import IssuedCertificate
from tenants.models import AuditLog
from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db
URL = '/compliance/certificates/'


@pytest.fixture
def world(org_a):
    year = make_year(org_a)
    year.is_current = True
    year.save()
    section = make_section(make_grade(year))
    s = make_student(org_a, section)
    StudentEnrollment.objects.create(student=s, grade=section.grade, section=section, academic_year=year,
                                     roll_number='1', enrolled_date=date(2026, 4, 1), is_current=True,
                                     notes='orig')
    return year, section, s


def issue(c, s):
    return c.post(URL, {'cert_type': 'tc', 'student': str(s.id), 'reason': 'Relocation'}, format='json')


def test_issue_cancel_reissue_cycle(org_a, make_client, world):
    year, section, s = world
    admin = make_client(org_a, 'school_admin')
    first = issue(admin, s).json()
    s.refresh_from_db()
    assert s.status == 'transferred'
    r = admin.post(f"{URL}{first['id']}/cancel/", {'reason': 'wrong DOB'}, format='json')
    assert r.status_code == 200 and 'warning' not in r.json()
    s.refresh_from_db()
    assert s.status == 'active' and s.current_section_id == section.id
    e = StudentEnrollment.objects.get(student=s)
    assert (e.status, e.is_current, e.exit_date, e.notes) == ('active', True, None, 'orig')
    second = issue(admin, s)
    assert second.status_code == 201, second.content
    # numbering is gap-free and the cancelled number stays in the register
    assert first['serial'] == 1 and second.json()['serial'] == 2
    assert IssuedCertificate.all_objects.filter(student=s, status='cancelled').count() == 1
    assert AuditLog.objects.filter(action='tc_cancel').exists()
    assert AuditLog.objects.filter(action='tc_issue').count() == 2


def test_cancel_does_not_clobber_changed_student(org_a, make_client, world):
    year, section, s = world
    admin = make_client(org_a, 'school_admin')
    first = issue(admin, s).json()
    # student was re-enrolled elsewhere after the TC
    other = make_section(make_grade(year))
    s.refresh_from_db()
    s.status, s.current_section = 'active', other
    s.save()
    r = admin.post(f"{URL}{first['id']}/cancel/", {'reason': 'oops'}, format='json')
    assert r.status_code == 200 and r.json()['status'] == 'cancelled' and r.json()['warning']
    s.refresh_from_db()
    assert s.current_section_id == other.id
    assert not StudentEnrollment.objects.get(student=s).is_current  # not reopened


def test_cancel_cc_leaves_student_alone(org_a, make_client, world):
    year, section, s = world
    admin = make_client(org_a, 'school_admin')
    cc = admin.post(URL, {'cert_type': 'cc', 'student': str(s.id)}, format='json').json()
    r = admin.post(f"{URL}{cc['id']}/cancel/", {'reason': 'x'}, format='json')
    assert r.status_code == 200 and 'warning' not in r.json()
    s.refresh_from_db()
    assert s.status == 'active'
