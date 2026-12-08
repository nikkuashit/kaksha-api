from datetime import date

from academics.models import Attendance
from .acad_people_helpers import *  # noqa

URL = '/academics/attendance/'


def _mark(student, d, status='present'):
    return Attendance.objects.create(student=student, section=student.current_section,
                                     academic_year=student.academic_year, date=d, status=status)


def _student_client(org, make_client, section=None):
    sc = make_client(org, 'student')
    me = make_student(org, section, user_profile=sc.profile)
    return sc, me


def test_student_reads_only_own_attendance(org_a, make_client):
    sc, me = _student_client(org_a, make_client)
    other = make_student(org_a, me.current_section)
    _mark(me, date(2026, 1, 5)), _mark(me, date(2026, 1, 6), 'absent'), _mark(other, date(2026, 1, 5))
    r = sc.get(URL, {'student_id': str(other.id), 'date_from': '2026-01-01', 'date_to': '2026-01-31'})
    assert r.status_code == 200
    assert {x['student'] for x in r.data['results']} == {str(me.id)}   # other-student filter ignored
    assert [(x['date'], x['status']) for x in r.data['results']] == [('2026-01-06', 'absent'), ('2026-01-05', 'present')]
    r = sc.get(URL, {'date_from': '2026-01-06', 'date_to': '2026-01-31'})
    assert [x['date'] for x in r.data['results']] == ['2026-01-06']


def test_student_period_rows_collapse_to_one_day(org_a, make_client):
    sc, me = _student_client(org_a, make_client)
    _mark(me, date(2026, 1, 5))
    r = sc.get(URL)
    assert len(r.data['results']) == 1


def test_student_without_record_gets_empty(org_a, make_client):
    sc = make_client(org_a, 'student')
    other = make_student(org_a)
    _mark(other, date(2026, 1, 5))
    assert sc.get(URL).data['results'] == []


def test_student_cannot_write_or_read_detail(org_a, make_client):
    sc, me = _student_client(org_a, make_client)
    att = _mark(me, date(2026, 1, 5))
    assert sc.get(f'{URL}{att.id}/').status_code == 403
    assert sc.patch(f'{URL}{att.id}/', {'status': 'absent'}, format='json').status_code == 403
    assert sc.post(URL, {}, format='json').status_code == 403
    assert sc.delete(f'{URL}{att.id}/').status_code == 403


def test_tenant_isolation_for_student_and_staff_unchanged(org_a, org_b, make_client):
    sc, me = _student_client(org_a, make_client)
    foreign = make_student(org_b)
    _mark(foreign, date(2026, 1, 5))
    assert sc.get(URL, {'student_id': str(foreign.id)}).data['results'] == []
    admin_b = make_client(org_b, 'school_admin')
    assert len(admin_b.get(URL).data['results']) == 1
    assert make_client(org_a, 'school_admin').get(URL).data['results'] == []
    assert make_client(org_a, 'parent').get(URL).status_code == 403
