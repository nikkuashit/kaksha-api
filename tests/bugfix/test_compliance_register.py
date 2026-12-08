"""TC / CC register: numbering, immutability, dues, duplicates, verify, PDF, tenancy."""
from datetime import date
from decimal import Decimal

import pytest

from academics.models import StudentEnrollment
from compliance.models import IssuedCertificate
from tenants.models import AuditLog
from tests.bugfix.money_helpers import make_fee, make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db
URL = '/compliance/certificates/'


@pytest.fixture
def world(org_a):
    year = make_year(org_a)
    year.is_current = True
    year.save()
    section = make_section(make_grade(year))
    return year, section


def issue(client, student, **kw):
    body = {'cert_type': 'tc', 'student': str(student.id), 'reason': 'Relocation', **kw}
    return client.post(URL, body, format='json')


def test_numbering_sequential_prefix_and_per_type(org_a, make_client, world):
    year, section = world
    admin = make_client(org_a, 'school_admin')
    assert admin.put(URL + 'series/', {'cert_type': 'tc', 'prefix': 'tc'}, format='json').json()['prefix'] == 'TC'
    admin.put(URL + 'series/', {'cert_type': 'tc', 'prefix': 'tfr'}, format='json')
    a, b = make_student(org_a, section), make_student(org_a, section)
    n1 = issue(admin, a).json()
    n2 = issue(admin, b).json()
    assert n1['number'].startswith('TFR-') and n1['number'].endswith('-0001') and n2['number'].endswith('-0002')
    cc = admin.post(URL, {'cert_type': 'cc', 'student': str(a.id)}, format='json').json()
    assert cc['number'].startswith('CC-') and cc['number'].endswith('-0001')
    # prefix locked after first issue
    assert admin.put(URL + 'series/', {'cert_type': 'tc', 'prefix': 'XX'}, format='json').status_code == 400
    assert admin.put(URL + 'series/', {'cert_type': 'tc', 'prefix': 'a/b'}, format='json').status_code == 400


def test_failed_issue_does_not_burn_a_number(org_a, make_client, world):
    year, section = world
    admin = make_client(org_a, 'school_admin')
    s = make_student(org_a, section)
    assert issue(admin, s).status_code == 201
    assert issue(admin, s).status_code == 400  # already issued, student left
    t = make_student(org_a, section)
    assert issue(admin, t).json()['serial'] == 2


def test_tc_marks_student_transferred_and_closes_enrollment(org_a, make_client, world):
    year, section = world
    admin = make_client(org_a, 'school_admin')
    s = make_student(org_a, section)
    StudentEnrollment.objects.create(student=s, grade=section.grade, section=section, academic_year=year,
                                     roll_number='1', enrolled_date=date(2026, 4, 1), is_current=True)
    r = issue(admin, s, issue_date='2026-12-01')
    assert r.status_code == 201 and r.json()['last_class'] == section.full_name
    s.refresh_from_db()
    assert s.status == 'transferred' and s.current_section is None
    e = StudentEnrollment.objects.get(student=s)
    assert (e.status, e.exit_reason, e.is_current) == ('transferred', 'transferred', False)
    assert AuditLog.objects.filter(action='tc_issue').exists()


def test_cc_does_not_change_student(org_a, make_client, world):
    year, section = world
    s = make_student(org_a, section)
    r = make_client(org_a, 'school_admin').post(URL, {'cert_type': 'cc', 'student': str(s.id)}, format='json')
    assert r.status_code == 201
    s.refresh_from_db()
    assert s.status == 'active' and s.current_section_id == section.id


def test_fee_dues_warn_then_acknowledge(org_a, make_client, world):
    fee = make_fee(org_a)
    admin = make_client(org_a, 'school_admin')
    chk = admin.get(f'{URL}dues-check/?student={fee.student_id}').json()
    assert chk['has_dues'] and chk['dues'] == '1000.00'
    r = issue(admin, fee.student)
    assert r.status_code == 409 and r.json()['code'] == 'fee_dues'
    fee.student.refresh_from_db()
    assert fee.student.status == 'active'
    r = issue(admin, fee.student, acknowledge_dues=True)
    assert r.status_code == 201 and r.json()['dues_acknowledged'] and r.json()['dues_amount'] == '1000.00'


def test_immutable_cancel_and_duplicate(org_a, make_client, world):
    year, section = world
    admin = make_client(org_a, 'school_admin')
    s = make_student(org_a, section)
    cert = issue(admin, s).json()
    obj = IssuedCertificate.all_objects.get(id=cert['id'])
    obj.reason = 'edited'
    with pytest.raises(PermissionError):
        obj.save()
    with pytest.raises(PermissionError):
        obj.delete()
    assert admin.patch(f"{URL}{cert['id']}/", {'reason': 'x'}, format='json').status_code == 405
    assert admin.delete(f"{URL}{cert['id']}/").status_code == 405
    # duplicate straight away is allowed (lost original); gets a new number
    dup = issue(admin, s, duplicate_of=cert['id']).json()
    assert dup['is_duplicate'] and dup['duplicate_of'] == cert['id'] and dup['serial'] == 2
    # cancel needs a reason, keeps the number in the register
    assert admin.post(f"{URL}{cert['id']}/cancel/", {}, format='json').status_code == 400
    c = admin.post(f"{URL}{cert['id']}/cancel/", {'reason': 'wrong DOB'}, format='json').json()
    assert c['status'] == 'cancelled'
    assert admin.post(f"{URL}{cert['id']}/cancel/", {'reason': 'again'}, format='json').status_code == 400
    assert AuditLog.objects.filter(action='tc_cancel').exists()
    assert len(admin.get(URL).json()['results']) == 2


def test_pdf_and_register_export(org_a, make_client, world):
    year, section = world
    admin = make_client(org_a, 'school_admin')
    s = make_student(org_a, section)
    cert = issue(admin, s).json()
    cc = admin.post(URL, {'cert_type': 'cc', 'student': str(s.id), 'conduct': 'Excellent'}, format='json').json()
    for c in (cert, cc):
        r = admin.get(f"{URL}{c['id']}/pdf/")
        assert r.status_code == 200 and r.content.startswith(b'%PDF')
    admin.post(f"{URL}{cert['id']}/cancel/", {'reason': 'x'}, format='json')
    assert admin.get(f"{URL}{cert['id']}/pdf/").content.startswith(b'%PDF')
    csv_r = admin.get(URL + 'export/?cert_type=tc')
    text = csv_r.content.decode('utf-8-sig')
    assert 'Register No' in text and cert['number'] in text and cc['number'] not in text
    assert admin.get(URL + 'export/?file_format=xlsx').content[:2] == b'PK'


def test_public_verify_minimal_fields(org_a, org_b, make_client, world):
    from rest_framework.test import APIClient
    year, section = world
    admin = make_client(org_a, 'school_admin')
    s = make_student(org_a, section)
    cert = issue(admin, s).json()
    anon = APIClient()
    r = anon.get('/compliance/verify/', {'org': org_a.slug, 'number': cert['number']})
    body = r.json()
    assert r.status_code == 200 and body['valid'] and body['status'] == 'issued'
    assert set(body) == {'valid', 'status', 'cert_type', 'number', 'school_name', 'student_name', 'issue_date',
                         'is_duplicate'}
    assert body['student_name'].endswith('T.')
    assert anon.get('/compliance/verify/', {'org': org_b.slug, 'number': cert['number']}).status_code == 404
    assert anon.get('/compliance/verify/', {'number': cert['number']}).status_code == 404
    admin.post(f"{URL}{cert['id']}/cancel/", {'reason': 'x'}, format='json')
    assert anon.get('/compliance/verify/', {'org': org_a.slug, 'number': cert['number']}).json()['valid'] is False


def test_tenant_isolation_and_roles(org_a, org_b, make_client, world):
    year, section = world
    admin = make_client(org_a, 'school_admin')
    s = make_student(org_a, section)
    cert = issue(admin, s).json()
    other = make_client(org_b, 'school_admin')
    assert other.get(URL).json()['results'] == []
    assert other.get(f"{URL}{cert['id']}/").status_code == 404
    assert other.get(f"{URL}{cert['id']}/pdf/").status_code == 404
    assert other.post(f"{URL}{cert['id']}/cancel/", {'reason': 'x'}, format='json').status_code == 404
    assert issue(other, s).status_code == 400  # other school's student
    assert make_client(org_a, 'school_admin', header_org=org_b).get(URL).status_code == 403
    for role in ('parent', 'student', 'school_staff'):
        assert make_client(org_a, role).get(URL).status_code == 403
        assert make_client(org_a, role).post(URL, {}, format='json').status_code == 403


def test_future_issue_date_is_rejected(org_a, make_client, world):
    from datetime import timedelta
    from django.utils import timezone
    year, section = world
    s = make_student(org_a, section)
    admin = make_client(org_a, 'school_admin')
    tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
    r = admin.post(URL, {'cert_type': 'cc', 'student': str(s.id), 'issue_date': tomorrow}, format='json')
    assert r.status_code == 400 and 'issue_date' in r.json()
    assert not IssuedCertificate.objects.filter(student=s).exists()
    # today and the past are fine (back-dating a register entry is legitimate)
    today = timezone.localdate().isoformat()
    assert admin.post(URL, {'cert_type': 'cc', 'student': str(s.id), 'issue_date': today}, format='json').status_code == 201
