import pytest

from student_leave.models import StudentLeaveRequest
from tests.student_leave.conftest import URL, body, d

pytestmark = pytest.mark.django_db


@pytest.fixture
def p(school):
    return school.guardian().client


def post(p, school, **kw):
    frm = kw.pop('frm', 1)
    to = kw.pop('to', None)
    return p.post(URL, body(school.student, frm=frm, to=to, **kw), format='json')


def test_single_day_defaults_to_date(p, school):
    data = body(school.student)
    del data['to_date']
    r = p.post(URL, data, format='json')
    assert r.status_code == 201 and r.json()['from_date'] == r.json()['to_date'] and r.json()['days'] == 1


def test_valid_range_counts_days(p, school):
    r = post(p, school, frm=1, to=3)
    assert r.status_code == 201 and r.json()['days'] == 3
    assert r.json()['status'] == 'pending' and r.json()['can_cancel'] is True


def test_end_before_start(p, school):
    r = post(p, school, frm=3, to=1)
    assert r.status_code == 400 and 'to_date' in str(r.json())


def test_past_limit(p, school):
    assert post(p, school, frm=-7).status_code == 201
    assert post(p, school, frm=-8).status_code == 400


def test_span_limit(p, school):
    assert post(p, school, frm=1, to=30).status_code == 201
    assert post(p, school, frm=40, to=70).status_code == 400  # 31 days


def test_far_future_refused(p, school):
    assert post(p, school, frm=400).status_code == 400


def test_bad_dates_and_missing_fields(p, school):
    assert p.post(URL, body(school.student, from_date='nope'), format='json').status_code == 400
    assert p.post(URL, {'student': str(school.student.pk)}, format='json').status_code == 400
    data = body(school.student)
    del data['student']
    assert p.post(URL, data, format='json').status_code == 400
    assert p.post(URL, body(school.student, reason_type='holiday'), format='json').status_code == 400


def test_other_needs_reason_sick_does_not(p, school):
    assert post(p, school, frm=1, reason_type='other', reason='').status_code == 400
    assert post(p, school, frm=1, reason_type='sick', reason='').status_code == 201


def test_reason_is_sanitised_and_capped(p, school):
    r = post(p, school, frm=1, reason='<script>alert(1)</script>Fever <b>high</b>\x01')
    assert r.status_code == 201
    assert r.json()['reason'] == 'alert(1)Fever high'
    assert post(p, school, frm=5, reason='x' * 501).status_code == 400
    assert post(p, school, frm=6, reason='x' * 500).status_code == 201


def test_half_day_rules(p, school):
    assert post(p, school, frm=1, to=2, half_day=True, session='morning').status_code == 400
    assert post(p, school, frm=1, half_day=True).status_code == 400
    assert post(p, school, frm=1, half_day=True, session='noon').status_code == 400
    r = post(p, school, frm=1, half_day=True, session='morning')
    assert r.status_code == 201 and r.json()['half_day'] is True and r.json()['session'] == 'morning'


def test_session_ignored_without_half_day(p, school):
    r = post(p, school, frm=1, session='morning')
    assert r.status_code == 201 and r.json()['session'] == ''


# ---- overlap ------------------------------------------------------------------------------
def test_overlap_rejected(p, school):
    assert post(p, school, frm=2, to=5).status_code == 201
    for frm, to in ((1, 2), (5, 7), (3, 4), (1, 8), (2, 2)):
        r = post(p, school, frm=frm, to=to)
        assert r.status_code == 400, (frm, to)
    assert post(p, school, frm=6, to=7).status_code == 201   # adjacent is fine
    assert StudentLeaveRequest.all_objects.count() == 2


def test_identical_dates_merge_into_existing(p, school):
    first = post(p, school, frm=2, to=3)
    again = post(p, school, frm=2, to=3, reason='Different words')
    assert again.status_code == 200 and again.json()['id'] == first.json()['id'] and again.json()['merged'] is True
    assert StudentLeaveRequest.all_objects.count() == 1


def test_cancelled_or_rejected_do_not_block(p, school):
    school.leave(frm=2, to=3, status='rejected')
    school.leave(frm=2, to=3, status='cancelled')
    assert post(p, school, frm=2, to=3).status_code == 201


def test_approved_blocks_too(p, school):
    school.leave(frm=2, to=3, status='approved')
    assert post(p, school, frm=3, to=4).status_code == 400


def test_morning_and_afternoon_half_days_can_coexist(p, school):
    assert post(p, school, frm=2, half_day=True, session='morning').status_code == 201
    assert post(p, school, frm=2, half_day=True, session='afternoon').status_code == 201
    assert post(p, school, frm=2).status_code == 400          # a full day clashes with both
    assert post(p, school, frm=2, half_day=True, session='afternoon').status_code == 200  # identical -> merge


def test_overlap_is_per_student(school, p):
    from tests.bugfix.acad_people_helpers import make_student
    sib = make_student(school.org, school.section)
    g = school.guardian(student=sib)
    assert post(p, school, frm=2, to=3).status_code == 201
    assert g.client.post(URL, body(sib, frm=2, to=3), format='json').status_code == 201


def test_deleted_request_does_not_block(p, school):
    r = school.leave(frm=2, to=3)
    r.soft_delete()
    assert post(p, school, frm=2, to=3).status_code == 201


def test_list_filters_validate(school):
    school.leave()
    a = school.admin
    assert a.get(f'{URL}?status=bogus').status_code == 400
    assert a.get(f'{URL}?student=zzz').status_code == 400
    assert a.get(f'{URL}?date_from=zzz').status_code == 400
    assert a.get(f'{URL}?section=zzz').status_code == 400
    assert a.get(f'{URL}?status=pending,approved').json()['count'] == 1


def test_list_filters_work(school):
    from tests.bugfix.acad_people_helpers import make_student
    other_sec_student = make_student(school.org)
    a = school.leave(frm=1, to=2)
    b = school.leave(frm=10, to=11, status='approved')
    c = school.leave(student=other_sec_student, frm=1)
    adm = school.admin

    def ids(q):
        return {r['id'] for r in adm.get(f'{URL}?{q}').json()['results']}
    assert ids('status=approved') == {str(b.pk)}
    assert ids(f'student={other_sec_student.pk}') == {str(c.pk)}
    assert ids(f'section={school.section.pk}') == {str(a.pk), str(b.pk)}
    assert ids(f'date_from={d(9)}') == {str(b.pk)}
    assert ids(f'date_to={d(3)}') == {str(a.pk), str(c.pk)}
    assert ids(f'date_from={d(2)}&date_to={d(2)}') == {str(a.pk)}
