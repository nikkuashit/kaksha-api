"""Teacher-by-period matrix and "where is this student now" (gate and office tools)."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from academics.models import AcademicYear, Attendance, Grade, Section
from academics.models_safety import StudentAlert
from tenants.models import AuditLog
from tests.bugfix.acad_helpers import make_student, make_subject
from tests.bugfix.ops_a_helpers import make_employee
from timetable.models import Period, SubstitutionEntry, TimetableEntry, TimetableTemplate

pytestmark = pytest.mark.django_db
WED = date(2026, 12, 16)                      # a Wednesday (weekday 2)
IST = ZoneInfo('Asia/Kolkata')


def at(day, hh, mm=0):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=IST)


class World:
    def __init__(self, org, make_client):
        self.org = org
        self.year = AcademicYear.all_objects.create(organization=org, name=f'AY-{org.slug}', start_date=WED - timedelta(days=200),
                                                    end_date=WED + timedelta(days=100), is_current=True)
        grade = Grade.objects.create(number=5, name='Class 5', academic_year=self.year)
        self.a = Section.objects.create(grade=grade, name='A', academic_year=self.year, room_number='12')
        self.b = Section.objects.create(grade=grade, name='B', academic_year=self.year, room_number='13')
        self.admin = make_client(org, 'school_admin')
        self.teacher = make_client(org, 'school_staff')
        self.t1 = make_employee(org, self.teacher.user)
        self.t2 = make_employee(org, make_client(org, 'school_staff').user)
        self.t3 = make_employee(org, make_client(org, 'school_staff').user)         # teaches nothing: not in the matrix
        self.maths, self.sci = make_subject(org), make_subject(org)
        self.template = TimetableTemplate.objects.create(name='T', academic_year=self.year, is_default=True)
        mk = lambda name, s, e, n, kind='regular': Period.all_objects.create(  # noqa: E731
            organization=org, name=name, start_time=s, end_time=e, display_order=n, period_type=kind)
        self.p1 = mk('Period 1', time(9), time(9, 45), 1)
        self.brk = mk('Break', time(9, 45), time(10), 2, 'break')
        self.p2 = mk('Period 2', time(10), time(10, 45), 3)
        self.p3 = mk('Period 3', time(10, 45), time(11, 30), 4)
        e = lambda sec, subj, emp, p, room='': TimetableEntry.objects.create(  # noqa: E731
            template=self.template, section=sec, subject=subj, teacher=emp, period=p, day_of_week=2, room=room)
        self.e_a1 = e(self.a, self.maths, self.t1, self.p1, 'Lab 1')
        self.e_a2 = e(self.a, self.sci, self.t2, self.p2)
        self.e_b1 = e(self.b, self.sci, self.t2, self.p1)
        self.student = make_student(org, self.a)


@pytest.fixture
def w(org_a, make_client):
    return World(org_a, make_client)


@pytest.fixture
def clock(monkeypatch):
    """Set the school's 'now' (IST) for the views."""
    def setter(when):
        monkeypatch.setattr('timetable.views_matrix.school_now', lambda org: when)
    return setter


MATRIX = '/timetable/matrix/'


def locate(client, student):
    return client.get(f'/academics/students/{student.id}/locate/')


# ------------------------------------------------------------------ matrix


def test_matrix_rows_cells_load_and_free_periods(w, clock):
    clock(at(WED, 10))
    body = w.admin.get(MATRIX).json()
    assert body['day_name'] == 'Wednesday' and body['template']['id'] == str(w.template.id)
    assert [p['type'] for p in body['periods']] == ['regular', 'break', 'regular', 'regular']
    rows = {t['name']: t for t in body['teachers']}
    assert set(rows) == {w.t1.full_name, w.t2.full_name}                    # the teacher with no lessons is not listed
    t1, t2 = rows[w.t1.full_name], rows[w.t2.full_name]
    assert t1['load'] == 1 and t1['free_periods'] == 2 and t1['cells'][str(w.p1.id)]['room'] == 'Lab 1'
    assert t2['load'] == 2 and t2['free_periods'] == 1
    assert t2['cells'][str(w.p2.id)] == {**t2['cells'][str(w.p2.id)], 'section': w.a.full_name, 'room': '12', 'clash': False}
    free = body['free_by_period']
    assert free[str(w.p1.id)] == [] and free[str(w.p3.id)] == sorted([w.t1.full_name, w.t2.full_name], key=str.lower)
    assert str(w.brk.id) not in free                                         # breaks are not teaching slots


def test_a_teacher_in_two_sections_at_once_is_a_clash(w, clock):
    clock(at(WED, 10))
    third = Section.objects.create(grade=w.a.grade, name='C', academic_year=w.year)
    TimetableEntry.objects.create(template=w.template, section=third, subject=w.maths, teacher=w.t1, period=w.p1, day_of_week=2)
    body = w.admin.get(MATRIX).json()
    assert len(body['clashes']) == 1
    c = body['clashes'][0]
    assert c['teacher'] == w.t1.full_name and c['period_id'] == str(w.p1.id) and c['sections'] == sorted([w.a.full_name, third.full_name])
    row = next(t for t in body['teachers'] if t['name'] == w.t1.full_name)
    assert row['cells'][str(w.p1.id)]['clash'] is True


def test_a_substitution_moves_the_lesson_for_that_date_only(w, clock):
    SubstitutionEntry.objects.create(original_entry=w.e_a2, substitute_teacher=w.t3, date=WED, reason='leave', status='approved')
    clock(at(WED, 10))
    body = w.admin.get(MATRIX).json()
    rows = {t['name']: t for t in body['teachers']}
    away = rows[w.t2.full_name]['cells'][str(w.p2.id)]
    assert away['free'] is True and away['covered_by'] == w.t3.full_name
    assert w.t2.full_name in body['free_by_period'][str(w.p2.id)]
    cover = rows[w.t3.full_name]['cells'][str(w.p2.id)]
    assert cover['covering_for'] == w.t2.full_name and w.t3.full_name not in body['free_by_period'][str(w.p2.id)]
    other_day = w.admin.get(MATRIX, {'date': (WED + timedelta(days=7)).isoformat()}).json()
    assert w.t3.full_name not in {t['name'] for t in other_day['teachers']}          # a different date: no cover


def test_a_pending_substitution_does_not_move_anything(w, clock):
    SubstitutionEntry.objects.create(original_entry=w.e_a2, substitute_teacher=w.t3, date=WED, reason='x', status='pending')
    clock(at(WED, 10))
    assert w.t3.full_name not in {t['name'] for t in w.admin.get(MATRIX).json()['teachers']}


def test_lessons_with_no_teacher_are_listed_separately(w, clock):
    clock(at(WED, 10))
    TimetableEntry.objects.create(template=w.template, section=w.b, subject=w.maths, teacher=None, period=w.p3, day_of_week=2)
    body = w.admin.get(MATRIX).json()
    assert [(u['section'], u['period_id']) for u in body['unassigned']] == [(w.b.full_name, str(w.p3.id))]


def test_the_week_view_keys_cells_by_day_and_period(w, clock):
    clock(at(WED, 10))
    TimetableEntry.objects.create(template=w.template, section=w.a, subject=w.maths, teacher=w.t1, period=w.p3, day_of_week=4)
    body = w.admin.get(MATRIX, {'week': 1}).json()
    assert body['week'] is True
    t1 = next(t for t in body['teachers'] if t['name'] == w.t1.full_name)
    assert set(t1['cells']) == {f'2:{w.p1.id}', f'4:{w.p3.id}'} and t1['load'] == 2


def test_who_may_see_it_and_what_bad_input_does(w, org_b, make_client, clock):
    clock(at(WED, 10))
    assert w.teacher.get(MATRIX).status_code == 200
    for role in ('clerk', 'counsellor', 'accountant', 'nurse', 'parent', 'student', 'driver'):
        assert make_client(w.org, role).get(MATRIX).status_code == 403, role
    assert w.admin.get(MATRIX, {'day': '9'}).status_code == 400
    assert w.admin.get(MATRIX, {'date': 'soon'}).status_code == 400
    theirs = make_client(org_b, 'school_admin').get(MATRIX, {'template': str(w.template.id)}).json()
    assert theirs['template'] is None and theirs['teachers'] == []                       # another school's template: nothing


# ------------------------------------------------------------------ locate


def test_during_a_lesson_it_says_where_the_student_should_be(w, clock):
    clock(at(WED, 10, 15))
    body = locate(w.admin, w.student).json()
    assert body['now']['kind'] == 'regular' and body['now']['period']['name'] == 'Period 2'
    assert body['expected'] == {'section': w.a.full_name, 'subject': w.sci.name, 'teacher': w.t2.full_name, 'room': '12', 'note': ''}
    assert body['attendance'] == {'today_status': 'not_marked', 'period_status': None, 'on_leave': False}
    assert f'should be in {w.sci.name} in {w.a.full_name} room 12 with {w.t2.full_name} (Period 2, 10:00 to 10:45)' in body['summary']
    assert 'Attendance not marked yet today.' in body['summary']


def test_the_lesson_room_wins_over_the_home_room(w, clock):
    clock(at(WED, 9, 10))
    assert locate(w.admin, w.student).json()['expected']['room'] == 'Lab 1'


def test_a_covering_teacher_is_shown_and_flagged(w, clock):
    SubstitutionEntry.objects.create(original_entry=w.e_a2, substitute_teacher=w.t3, date=WED, reason='x', status='completed')
    clock(at(WED, 10, 15))
    exp = locate(w.admin, w.student).json()['expected']
    assert exp['teacher'] == w.t3.full_name and exp['note'] == 'substitute teacher'


def test_break_before_after_and_a_day_without_classes(w, clock):
    for when, kind in ((at(WED, 9, 50), 'break'), (at(WED, 7, 30), 'before_school'), (at(WED, 16), 'after_school'),
                       (at(date(2026, 12, 20), 10), 'holiday_or_weekend')):
        clock(when)
        body = locate(w.admin, w.student).json()
        assert body['now']['kind'] == kind, kind
        assert (body['now']['period'] is not None) is (kind == 'break'), kind          # a break is a period of the bell, the rest are not
        assert body['expected']['room'] == '12' and 'home room is 12' in body['summary'], kind


def test_a_free_period_and_a_school_with_no_timetable(w, clock):
    clock(at(WED, 11))                                               # Period 3: section A has nothing then
    body = locate(w.admin, w.student).json()
    assert body['expected']['note'] == 'free period' and 'free period' in body['summary']
    Period.all_objects.filter(organization=w.org).delete()
    assert locate(w.admin, w.student).json()['now']['kind'] == 'no_timetable'


def test_attendance_today_for_the_day_and_for_this_period(w, clock):
    clock(at(WED, 10, 15))
    Attendance.objects.create(student=w.student, section=w.a, academic_year=w.year, date=WED, period=w.p2, status='absent')
    body = locate(w.admin, w.student).json()
    assert body['attendance']['today_status'] == 'absent' and body['attendance']['period_status'] == 'absent'
    assert 'Marked ABSENT today.' in body['summary']
    Attendance.objects.all().delete()
    Attendance.objects.create(student=w.student, section=w.a, academic_year=w.year, date=WED, status='present')
    assert locate(w.admin, w.student).json()['attendance']['today_status'] == 'present'


def test_approved_leave_is_reported(w, clock, monkeypatch):
    clock(at(WED, 10, 15))
    monkeypatch.setattr('student_leave.services.covered_student_ids', lambda org, day, ids=None: {str(w.student.id)})
    body = locate(w.admin, w.student).json()
    assert body['attendance']['on_leave'] is True and 'On approved leave today.' in body['summary']


def test_on_the_bus_right_now(w, clock):
    from transport.models import Route, StudentBoardingLog, Trip
    clock(at(WED, 10, 15))
    route = Route.all_objects.create(organization=w.org, name='North', code='N1')
    trip = Trip.objects.create(route=route, date=WED, trip_type='pickup', status='in_progress')
    log = StudentBoardingLog.objects.create(trip=trip, student=w.student, boarding_status='boarded')
    body = locate(w.admin, w.student).json()
    assert body['bus']['on_bus'] is True and body['bus']['route'] == 'North' and 'On the school bus right now (North).' in body['summary']
    StudentBoardingLog.objects.filter(pk=log.pk).update(boarding_status='alighted')
    after = locate(w.admin, w.student).json()['bus']
    assert after['on_bus'] is False and after['last_status'] == 'alighted'
    Trip.objects.filter(pk=trip.pk).update(status='completed')
    StudentBoardingLog.objects.filter(pk=log.pk).update(boarding_status='boarded')
    assert locate(w.admin, w.student).json()['bus']['on_bus'] is False                  # boarded, but that trip has ended


def test_safety_alerts_are_included_for_the_gate(w, clock):
    clock(at(WED, 10, 15))
    StudentAlert.objects.create(organization=w.org, student=w.student, type='custom', severity='critical', title='Do not release',
                                detail='Only the father may collect', active=True)
    alerts = locate(w.admin, w.student).json()['alerts']
    assert {'severity': 'critical', 'title': 'Do not release', 'summary': 'Only the father may collect'} in alerts


def test_who_may_look_and_which_school(w, org_b, make_client, clock):
    clock(at(WED, 10, 15))
    for role in ('school_admin', 'school_staff', 'clerk', 'counsellor'):
        assert locate(make_client(w.org, role), w.student).status_code == 200, role
    for role in ('parent', 'student', 'driver', 'accountant', 'nurse'):
        assert locate(make_client(w.org, role), w.student).status_code == 403, role
    assert locate(make_client(org_b, 'school_admin'), w.student).status_code == 404


def test_each_lookup_is_audited_with_the_student_id_only(w, clock):
    clock(at(WED, 10, 15))
    locate(w.admin, w.student)
    row = AuditLog.objects.filter(organization=w.org, action='locate').latest('id')
    assert str(w.student.id) in str(row.changes) and w.student.first_name not in str(row.changes)


def test_the_school_clock_is_the_school_time_zone_not_utc(w):
    from timetable.views_matrix import school_now
    assert str(school_now(w.org).tzinfo) == 'Asia/Kolkata'
