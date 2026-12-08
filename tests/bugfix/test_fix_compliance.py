"""3.7 a-d: TC issuing race guard, prefix type check, audit before-snapshot, co-scholastic soft-delete filter."""
import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from compliance import certificates as certs
from compliance.models import CoScholasticGrade, IssuedCertificate, StudentStatutoryProfile
from tenants.models import AuditLog
from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db
URL = '/compliance/certificates/'


@pytest.fixture
def world(org_a):
    year = make_year(org_a)
    year.is_current = True
    year.save()
    return year, make_section(make_grade(year))


class _Req:
    class user:
        is_authenticated = False


def test_issue_reads_fresh_state_inside_the_transaction(org_a, world):
    """A request holding a stale Student (loaded before a concurrent TC was issued) must not issue a second TC."""
    year, section = world
    student = make_student(org_a, section)
    stale = type(student).all_objects.get(pk=student.pk)          # what the view loaded before the race
    admin_req = _Req()
    first = certs.issue_certificate(admin_req, org_a, cert_type='tc', student=student, reason='x')
    assert first.number.endswith('-0001')
    with pytest.raises(ValidationError):                              # stale.status is still 'active'
        certs.issue_certificate(admin_req, org_a, cert_type='tc', student=stale, reason='y')
    assert IssuedCertificate.all_objects.filter(student=student, cert_type='tc', is_duplicate=False).count() == 1


def test_original_cc_cannot_be_issued_twice(org_a, world):
    year, section = world
    student = make_student(org_a, section)
    stale = type(student).all_objects.get(pk=student.pk)
    certs.issue_certificate(_Req(), org_a, cert_type='cc', student=student)
    with pytest.raises(ValidationError):
        certs.issue_certificate(_Req(), org_a, cert_type='cc', student=stale)
    assert IssuedCertificate.all_objects.filter(student=student, cert_type='cc').count() == 1


def test_student_row_is_locked_when_issuing(org_a, world, monkeypatch):
    year, section = world
    student = make_student(org_a, section)
    from academics.models import Student
    calls = []
    real = Student.all_objects.__class__.select_for_update

    def spy(self, *a, **k):
        calls.append(self.model.__name__)
        return real(self, *a, **k)

    monkeypatch.setattr(Student.all_objects.__class__, 'select_for_update', spy)
    certs.issue_certificate(_Req(), org_a, cert_type='tc', student=student)
    assert 'Student' in calls and 'CertificateSeries' in calls


@pytest.mark.parametrize('bad', [5, 1.5, ['TC'], {'a': 1}, True])
def test_non_string_prefix_is_400(org_a, make_client, world, bad):
    admin = make_client(org_a, 'school_admin')
    r = admin.put(URL + 'series/', {'cert_type': 'tc', 'prefix': bad}, format='json')
    assert r.status_code == 400, r.content
    assert 'prefix' in r.json() or 'prefix' in str(r.json())


def test_string_prefix_still_works(org_a, make_client, world):
    admin = make_client(org_a, 'school_admin')
    r = admin.put(URL + 'series/', {'cert_type': 'tc', 'prefix': 'tfr'}, format='json')
    assert r.status_code == 200 and r.json()['prefix'] == 'TFR'


def test_audit_before_is_none_for_first_save_then_a_snapshot(org_a, make_client, world):
    year, section = world
    student = make_student(org_a, section)
    admin = make_client(org_a, 'school_admin')
    url = f'/compliance/student-profiles/{student.id}/'
    assert admin.put(url, {'social_category': 'sc'}, format='json').status_code == 200
    assert admin.put(url, {'social_category': 'obc'}, format='json').status_code == 200
    logs = list(AuditLog.objects.filter(action='statutory_profile_update').order_by('created_at'))
    assert len(logs) == 2
    first, second = logs
    assert first.changes['before'] == {}                      # nothing existed: no bogus "before" snapshot
    assert first.changes['after']['social_category'] == 'sc'
    assert second.changes['before']['social_category'] == 'sc'
    assert second.changes['after']['social_category'] == 'obc'
    assert StudentStatutoryProfile.all_objects.get(student=student).social_category == 'obc'


def test_audit_before_snapshot_logic(org_a, world):
    """The unsaved profile of a first PUT is 'adding'; a saved one is not."""
    year, section = world
    student = make_student(org_a, section)
    fresh = StudentStatutoryProfile(student=student, organization=org_a)
    assert fresh.pk and fresh._state.adding is True      # pk is truthy even before the first save
    fresh.save()
    assert StudentStatutoryProfile.all_objects.get(pk=fresh.pk)._state.adding is False


def test_co_scholastic_list_hides_soft_deleted_students(org_a, make_client, world):
    year, section = world
    keep, gone = make_student(org_a, section), make_student(org_a, section)
    for s in (keep, gone):
        CoScholasticGrade.all_objects.create(organization=org_a, student=s, academic_year=year, term='term1',
                                             area='art', grade='A')
    type(gone).all_objects.filter(pk=gone.pk).update(deleted_at=timezone.now())
    admin = make_client(org_a, 'school_admin')
    rows = admin.get('/compliance/co-scholastic/').json()
    rows = rows['results'] if isinstance(rows, dict) else rows
    assert [r['student'] for r in rows] == [str(keep.id)]
