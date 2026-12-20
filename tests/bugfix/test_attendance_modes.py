"""Configurable attendance mode: once a day ('daily') or period by period ('period')."""
import csv
import io
from datetime import time, timedelta
from unittest import mock

import pytest
from django.core.management import call_command
from django.utils import timezone

from academics import attendance_modes as am
from academics.models import AcademicYear, Attendance, AttendanceSettings, Grade, Section
from tenants.models import AuditLog, Organization
from timetable.models import Period, SubstitutionEntry, TimetableEntry, TimetableTemplate

from .acad_people_helpers import link, make_parent, make_student, make_subject
from .ops_a_helpers import make_employee

pytestmark = pytest.mark.django_db

TODAY = timezone.localdate()
SETTINGS = '/academics/attendance-settings/current/'
BULK = '/academics/attendance/bulk-create/'
ALLP = '/academics/attendance/mark-all-present/'
ROSTER = '/academics/attendance/period-roster/'
MINE = '/academics/attendance/my-periods/'
SUMMARY = '/academics/attendance/day-summary/'
ABSENT = '/academics/attendance/absentees/'
CHRONIC = '/academics/attendance/chronic-absence/'


# ------------------------------------------------------------------ builders

class World:
    """One school: current year, a section with 4 students, 3 periods, a default timetable."""

    def __init__(self, org, make_client, mode='period'):
        self.org = org
        self.year = AcademicYear.all_objects.create(
            organization=org, name=f'AY-{org.slug}', start_date=TODAY - timedelta(days=300),
            end_date=TODAY + timedelta(days=60), is_current=True)
        grade = Grade.objects.create(number=5, name='Class 5', academic_year=self.year)
        self.section = Section.objects.create(grade=grade, name='A', academic_year=self.year)
        AttendanceSettings.all_objects.update_or_create(organization=org, defaults={'mode': mode})
        self.admin = make_client(org, 'school_admin')
        self.teacher = make_client(org, 'school_staff')       # teaches P1 and P2
        self.other = make_client(org, 'school_staff')         # teaches P3
        self.t_emp = make_employee(org, self.teacher.user)
        self.o_emp = make_employee(org, self.other.user)
        self.subject = make_subject(org)
        self.template = TimetableTemplate.objects.create(name='T', academic_year=self.year, is_default=True)
        self.periods = [
            Period.all_objects.create(organization=org, name=f'P{i}', start_time=time(8 + i), end_time=time(9 + i),
                                      display_order=i) for i in (1, 2, 3)]
        self.entries = []
        for p, emp in zip(self.periods, (self.t_emp, self.t_emp, self.o_emp)):
            self.entries.append(TimetableEntry.objects.create(
                template=self.template, section=self.section, subject=self.subject, teacher=emp, period=p,
                day_of_week=TODAY.weekday()))
        self.students = [make_student(org, self.section) for _ in range(4)]

    def mark(self, student, period, status, day=None):
        return Attendance.objects.create(
            student=student, section=self.section, academic_year=self.year, date=day or TODAY,
            period=period, status=status)

    def daily(self, student, status, day=None):
        return Attendance.objects.create(
            student=student, section=self.section, academic_year=self.year, date=day or TODAY, status=status)

    def body(self, period=None, status='present', day=None, students=None):
        b = {'section_id': str(self.section.id), 'date': str(day or TODAY),
             'attendance_records': [{'student_id': str(s.id), 'status': status} for s in (students or self.students)]}
        if period is not None:
            b['period'] = str(period.id)
        return b


@pytest.fixture
def w(org_a, make_client):
    return World(org_a, make_client, 'period')


@pytest.fixture
def org_c(db):
    return Organization.objects.create(name='School C', slug='school-c', email='c@example.com', city='Pune')


@pytest.fixture
def wd(org_c, make_client):
    """A once-a-day school (its own organisation, so tests can hold both worlds at once)."""
    return World(org_c, make_client, 'daily')


# ------------------------------------------------------------------ derive_day_status

@pytest.mark.parametrize('statuses,threshold,expected', [
    ([], 50, ('no_record', 0, 0)),
    (['present'], 50, ('present', 1, 1)),
    (['absent'], 50, ('absent', 0, 1)),
    (['late'], 50, ('late', 1, 1)),
    (['excused'], 50, ('excused', 0, 1)),
    (['present', 'absent'], 50, ('present', 1, 2)),       # exactly the threshold counts
    (['present', 'absent'], 51, ('partial', 1, 2)),
    (['present', 'absent', 'absent'], 50, ('partial', 1, 3)),
    (['present', 'present', 'absent'], 50, ('present', 2, 3)),
    (['present', 'present', 'absent'], 67, ('partial', 2, 3)),
    (['present', 'present', 'absent'], 66, ('present', 2, 3)),
    (['absent', 'absent'], 1, ('absent', 0, 2)),
    (['present', 'late', 'present'], 100, ('late', 3, 3)),
    (['late', 'absent', 'absent'], 50, ('partial', 1, 3)),
    (['late', 'absent'], 50, ('late', 1, 2)),
    (['excused', 'absent'], 50, ('absent', 0, 2)),
    (['excused', 'present'], 50, ('present', 1, 2)),
    (['present'] * 4, 100, ('present', 4, 4)),
    (['present'] * 3 + ['absent'], 100, ('partial', 3, 4)),
])
def test_derive_day_status_table(statuses, threshold, expected):
    d = am.derive_day_status(statuses, threshold)
    assert (d['status'], d['present_periods'], d['total_periods']) == expected


def test_single_daily_record_maps_to_itself():
    for st in ('present', 'absent', 'late', 'excused'):
        assert am.derive_day_status([st])['status'] == st


# ------------------------------------------------------------------ settings

def test_settings_get_creates_defaults_for_any_member(org_a, make_client):
    assert not AttendanceSettings.all_objects.filter(organization=org_a).exists()
    for role in ('school_admin', 'school_staff', 'parent', 'student'):
        r = make_client(org_a, role).get(SETTINGS)
        assert r.status_code == 200, (role, r.content)
    d = r.data
    assert d['mode'] == 'daily' and d['daily_present_threshold_percent'] == 50
    assert d['allow_backdated_entry'] is True and d['max_backdated_days'] == 7
    assert d['notify_parents_on_absent'] is False and d['low_attendance_threshold'] == 75
    assert d['mode_changed_at'] is None and d['warning'] is None
    assert AttendanceSettings.all_objects.filter(organization=org_a).count() == 1


def test_settings_patch_roles(org_a, make_client):
    for role in ('school_staff', 'parent', 'student'):
        assert make_client(org_a, role).patch(SETTINGS, {'mode': 'period'}, format='json').status_code == 403
    assert make_client(org_a, 'school_admin').patch(SETTINGS, {'mode': 'period'}, format='json').status_code == 200
    anon = make_client(org_a, 'school_admin')
    anon.credentials()
    assert anon.get(SETTINGS).status_code in (401, 403)


def test_settings_patch_updates_and_validates(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    r = c.patch(SETTINGS, {'daily_present_threshold_percent': 60, 'max_backdated_days': 3,
                           'notify_parents_on_absent': True, 'low_attendance_threshold': 80}, format='json')
    assert r.status_code == 200, r.content
    assert r.data['daily_present_threshold_percent'] == 60 and r.data['max_backdated_days'] == 3
    assert r.data['notify_parents_on_absent'] is True and r.data['low_attendance_threshold'] == 80
    for bad in ({'mode': 'hourly'}, {'daily_present_threshold_percent': 0}, {'daily_present_threshold_percent': 101},
                {'max_backdated_days': -1}, {'low_attendance_threshold': 120}):
        assert c.patch(SETTINGS, bad, format='json').status_code == 400, bad


def test_switch_without_records_has_no_warning_and_is_audited(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    r = c.patch(SETTINGS, {'mode': 'period'}, format='json')
    assert r.status_code == 200 and r.data['mode'] == 'period' and r.data['warning'] is None
    assert r.data['mode_changed_at'] is not None
    row = AttendanceSettings.all_objects.get(organization=org_a)
    assert row.mode_changed_by_id == c.profile.id
    log = AuditLog.objects.filter(organization=org_a, model_name__icontains='attendancesettings').latest('created_at')
    assert log.changes['extra']['mode'] == 'period'
    assert log.changes['after']['mode'] == 'period'


def test_switch_with_records_warns_and_never_rewrites_old_rows(w):
    w.daily(w.students[0], 'absent')
    r = w.admin.patch(SETTINGS, {'mode': 'daily'}, format='json')
    assert r.data['warning'] == 'Earlier records keep their original style; new records follow the new mode'
    r = w.admin.patch(SETTINGS, {'mode': 'period'}, format='json')
    assert r.data['warning']
    assert r.data['mode'] == 'period'
    rows = Attendance.objects.all()
    assert rows.count() == 1 and rows[0].period_id is None and rows[0].status == 'absent'
    # same mode again: nothing to warn about
    assert w.admin.patch(SETTINGS, {'mode': 'period'}, format='json').data['warning'] is None


def test_settings_are_per_school(org_a, org_b, make_client):
    make_client(org_a, 'school_admin').patch(SETTINGS, {'mode': 'period'}, format='json')
    assert make_client(org_b, 'school_admin').get(SETTINGS).data['mode'] == 'daily'


def test_legacy_settings_viewset_cannot_change_mode(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    c.get(SETTINGS)
    row = AttendanceSettings.all_objects.get(organization=org_a)
    c.patch(f'/academics/attendance-settings/{row.id}/', {'mode': 'period'}, format='json')
    row.refresh_from_db()
    assert row.mode == 'daily'


# ------------------------------------------------------------------ marking rules

def test_daily_mode_rejects_period(wd):
    r = wd.admin.post(BULK, wd.body(period=wd.periods[0]), format='json')
    assert r.status_code == 400 and 'once a day' in r.data['error']
    r = wd.admin.post(ALLP, {'class_id': str(wd.section.id), 'date': str(TODAY), 'period': str(wd.periods[0].id)},
                      format='json')
    assert r.status_code == 400
    assert Attendance.objects.count() == 0


def test_daily_mode_unchanged(wd):
    assert wd.teacher.post(BULK, wd.body(), format='json').status_code == 201
    assert wd.teacher.post(BULK, wd.body(status='absent'), format='json').data['updated'] == 4
    assert Attendance.objects.filter(period__isnull=True).count() == 4
    assert set(Attendance.objects.values_list('status', flat=True)) == {'absent'}


def test_period_mode_requires_period(w):
    r = w.admin.post(BULK, w.body(), format='json')
    assert r.status_code == 400 and 'period is required' in r.data['error']
    r = w.admin.post(ALLP, {'class_id': str(w.section.id), 'date': str(TODAY)}, format='json')
    assert r.status_code == 400
    r = w.admin.post(BULK, dict(w.body(), period='00000000-0000-0000-0000-000000000000'), format='json')
    assert r.status_code == 400


def test_period_of_another_school_rejected(w, org_b):
    foreign = Period.all_objects.create(organization=org_b, name='X', start_time=time(8), end_time=time(9))
    assert w.admin.post(BULK, w.body(period=foreign), format='json').status_code == 400


def test_teacher_marks_only_own_periods(w):
    p1, p2, p3 = w.periods
    assert w.teacher.post(BULK, w.body(p1), format='json').status_code == 201
    assert w.teacher.post(BULK, w.body(p3), format='json').status_code == 403
    assert w.other.post(BULK, w.body(p3), format='json').status_code == 201
    assert w.other.post(BULK, w.body(p1), format='json').status_code == 403
    assert w.admin.post(BULK, w.body(p3, 'absent'), format='json').status_code == 201
    assert Attendance.objects.filter(period=p3, status='absent').count() == 4
    assert Attendance.objects.filter(period=p1).count() == 4


def test_class_teacher_may_mark_any_period(w):
    w.section.class_teacher = w.other.profile
    w.section.save()
    assert w.other.post(BULK, w.body(w.periods[0]), format='json').status_code == 201


def test_period_not_taught_that_weekday_is_refused_for_teacher(w):
    TimetableEntry.objects.filter(period=w.periods[0]).update(day_of_week=(TODAY.weekday() + 1) % 7)
    assert w.teacher.post(BULK, w.body(w.periods[0]), format='json').status_code == 403


def test_substitute_may_mark_and_original_teacher_may_not(w):
    p3 = w.periods[2]
    SubstitutionEntry.objects.create(original_entry=w.entries[2], substitute_teacher=w.t_emp, date=TODAY,
                                     reason='leave', status='approved')
    assert w.teacher.post(BULK, w.body(p3), format='json').status_code == 201
    assert w.other.post(BULK, w.body(p3), format='json').status_code == 403


def test_pending_substitution_does_not_change_who_marks(w):
    p3 = w.periods[2]
    SubstitutionEntry.objects.create(original_entry=w.entries[2], substitute_teacher=w.t_emp, date=TODAY,
                                     reason='leave', status='pending')
    assert w.teacher.post(BULK, w.body(p3), format='json').status_code == 403
    assert w.other.post(BULK, w.body(p3), format='json').status_code == 201


def test_idempotent_resubmit_updates(w):
    p1 = w.periods[0]
    r = w.teacher.post(BULK, w.body(p1), format='json')
    assert (r.data['created'], r.data['updated']) == (4, 0)
    r = w.teacher.post(BULK, w.body(p1, 'absent'), format='json')
    assert (r.data['created'], r.data['updated']) == (0, 4)
    assert Attendance.objects.filter(period=p1).count() == 4
    assert set(Attendance.objects.filter(period=p1).values_list('status', flat=True)) == {'absent'}
    r = w.teacher.post(ALLP, {'class_id': str(w.section.id), 'date': str(TODAY), 'period': str(p1.id)}, format='json')
    assert r.status_code == 200 and r.data['count'] == 4
    assert set(Attendance.objects.filter(period=p1).values_list('status', flat=True)) == {'present'}
    assert Attendance.objects.count() == 4


def test_different_periods_are_different_rows(w):
    s = w.students[:1]
    w.admin.post(BULK, w.body(w.periods[0], students=s), format='json')
    w.admin.post(BULK, w.body(w.periods[1], 'absent', students=s), format='json')
    assert Attendance.objects.filter(student=s[0]).count() == 2


def test_db_constraints(w):
    from django.db import IntegrityError, transaction
    w.mark(w.students[0], w.periods[0], 'present')
    with pytest.raises(IntegrityError), transaction.atomic():
        w.mark(w.students[0], w.periods[0], 'absent')
    w.daily(w.students[0], 'present')          # a daily row beside it is fine (different shape)


def test_single_create_follows_mode(w):
    body = {'student': str(w.students[0].id), 'section': str(w.section.id), 'academic_year': str(w.year.id),
            'date': str(TODAY), 'status': 'present'}
    assert w.admin.post('/academics/attendance/', body, format='json').status_code == 400
    ok = w.admin.post('/academics/attendance/', dict(body, period=str(w.periods[0].id)), format='json')
    assert ok.status_code == 201, ok.content


def test_backdating_rules(w):
    p1 = w.periods[0]
    old = TODAY - timedelta(days=10)
    TimetableEntry.objects.filter(period=p1).update(day_of_week=old.weekday())
    assert w.teacher.post(BULK, w.body(p1, day=old), format='json').status_code == 400
    assert w.admin.post(BULK, w.body(p1, day=old), format='json').status_code == 201
    AttendanceSettings.all_objects.filter(organization=w.org).update(max_backdated_days=30)
    assert w.teacher.post(BULK, w.body(p1, day=old), format='json').status_code == 201
    AttendanceSettings.all_objects.filter(organization=w.org).update(allow_backdated_entry=False)
    yesterday = TODAY - timedelta(days=1)
    TimetableEntry.objects.filter(period=p1).update(day_of_week=yesterday.weekday())
    r = w.teacher.post(BULK, w.body(p1, day=yesterday), format='json')
    assert r.status_code == 400 and 'turned off' in r.data['error']
    assert w.admin.post(BULK, w.body(p1, day=yesterday), format='json').status_code == 201
    TimetableEntry.objects.filter(period=p1).update(day_of_week=TODAY.weekday())
    assert w.teacher.post(BULK, w.body(p1), format='json').status_code == 201      # today is always fine


def test_mark_audit_batch_carries_mode(w):
    w.teacher.post(BULK, w.body(w.periods[0]), format='json')
    log = AuditLog.objects.filter(organization=w.org, action='bulk').latest('created_at')
    assert log.changes['extra']['mode'] == 'period'


# ------------------------------------------------------------------ period roster

def test_period_roster(w):
    p1 = w.periods[0]
    w.mark(w.students[0], p1, 'absent')
    w.mark(w.students[1], p1, 'present')
    w.mark(w.students[2], w.periods[1], 'present')
    r = w.teacher.get(ROSTER, {'section': str(w.section.id), 'date': str(TODAY), 'period': str(p1.id)})
    assert r.status_code == 200, r.content
    assert r.data['marked'] == 2 and r.data['total_students'] == 4
    by = {s['student_id']: s['status'] for s in r.data['students']}
    assert by[str(w.students[0].id)] == 'absent' and by[str(w.students[1].id)] == 'present'
    assert by[str(w.students[2].id)] is None and by[str(w.students[3].id)] is None


def test_period_roster_rules(w, wd, org_b, make_client):
    q = {'section': str(w.section.id), 'date': str(TODAY), 'period': str(w.periods[0].id)}
    assert make_client(w.org, 'parent').get(ROSTER, q).status_code == 403
    assert w.admin.get(ROSTER, {'section': q['section'], 'date': q['date']}).status_code == 400   # no period
    AttendanceSettings.all_objects.create(organization=org_b, mode='period')
    assert make_client(org_b, 'school_admin').get(ROSTER, q).status_code == 404                  # isolation
    # daily school: 400
    r = wd.admin.get(ROSTER, {'section': str(wd.section.id), 'date': str(TODAY), 'period': str(wd.periods[0].id)})
    assert r.status_code == 400


# ------------------------------------------------------------------ my periods

def test_my_periods_lists_own_periods_with_counts(w):
    p1 = w.periods[0]
    w.mark(w.students[0], p1, 'present')
    w.mark(w.students[1], p1, 'late')
    w.mark(w.students[2], p1, 'absent')
    r = w.teacher.get(MINE, {'date': str(TODAY)})
    assert r.status_code == 200, r.content
    assert r.data['mode'] == 'period' and r.data['date'] == str(TODAY)
    items = r.data['items']
    assert [i['period_name'] for i in items] == ['P1', 'P2']
    first = items[0]
    assert first['entry_id'] == str(w.entries[0].id) and first['period_id'] == str(p1.id)
    assert first['start_time'] == '09:00' and first['end_time'] == '10:00'
    assert first['section_id'] == str(w.section.id) and first['subject'] == w.subject.name
    assert first['is_substitution'] is False
    assert (first['marked'], first['present_count'], first['absent_count'], first['total_students']) == (3, 2, 1, 4)
    assert items[1]['marked'] == 0
    assert [i['period_name'] for i in w.other.get(MINE, {'date': str(TODAY)}).data['items']] == ['P3']


def test_my_periods_substitution_in_and_out(w):
    SubstitutionEntry.objects.create(original_entry=w.entries[0], substitute_teacher=w.o_emp, date=TODAY,
                                     reason='x', status='approved')                     # teacher's P1 -> other
    SubstitutionEntry.objects.create(original_entry=w.entries[1], substitute_teacher=w.o_emp, date=TODAY,
                                     reason='x', status='pending')                      # not approved: ignored
    mine = w.teacher.get(MINE, {'date': str(TODAY)}).data['items']
    assert [i['period_name'] for i in mine] == ['P2']
    theirs = w.other.get(MINE, {'date': str(TODAY)}).data['items']
    assert [(i['period_name'], i['is_substitution']) for i in theirs] == [('P1', True), ('P3', False)]


def test_my_periods_other_weekday_and_admin_empty(w):
    tomorrow = TODAY + timedelta(days=1)
    assert w.teacher.get(MINE, {'date': str(tomorrow)}).data['items'] == []
    assert w.admin.get(MINE, {'date': str(TODAY)}).data['items'] == []
    assert w.teacher.get(MINE, {'date': 'nope'}).status_code == 400


def test_my_periods_daily_mode(wd):
    wd.section.class_teacher = wd.teacher.profile
    wd.section.save()
    wd.daily(wd.students[0], 'present')
    wd.daily(wd.students[1], 'absent')
    r = wd.teacher.get(MINE, {'date': str(TODAY)})
    assert r.data['mode'] == 'daily'
    s = r.data['sections'][0]
    assert s['section_id'] == str(wd.section.id)
    assert (s['marked'], s['present_count'], s['absent_count'], s['total_students']) == (2, 1, 1, 4)
    assert r.data['items'] == r.data['sections']
    assert wd.other.get(MINE, {'date': str(TODAY)}).data['sections'] == []


# ------------------------------------------------------------------ day summary

def _parent_for(w, make_client, student):
    pc = make_client(w.org, 'parent')
    link(student, make_parent(w.org, pc.profile))
    return pc


def test_day_summary_period_mode(w, make_client):
    s = w.students[0]
    w.mark(s, w.periods[0], 'present')
    w.mark(s, w.periods[1], 'absent')
    w.mark(s, w.periods[2], 'absent')
    yday = TODAY - timedelta(days=1)
    for p in w.periods:
        w.mark(s, p, 'present', day=yday)
    pc = _parent_for(w, make_client, s)
    r = pc.get(SUMMARY, {'student': str(s.id), 'from': str(yday), 'to': str(TODAY)})
    assert r.status_code == 200, r.content
    assert r.data['mode'] == 'period'
    by = {d['date']: d for d in r.data['results']}
    assert by[str(yday)]['status'] == 'present' and by[str(yday)]['present_periods'] == 3
    assert by[str(TODAY)]['status'] == 'partial'
    assert (by[str(TODAY)]['present_periods'], by[str(TODAY)]['total_periods']) == (1, 3)
    assert [(p['period_name'], p['status']) for p in by[str(TODAY)]['periods']] == [
        ('P1', 'present'), ('P2', 'absent'), ('P3', 'absent')]
    assert by[str(TODAY)]['periods'][0]['period_id'] == str(w.periods[0].id)


def test_day_summary_daily_mode_and_include_empty(wd, make_client):
    s = wd.students[0]
    wd.daily(s, 'late')
    r = wd.admin.get(SUMMARY, {'student': str(s.id), 'from': str(TODAY - timedelta(days=2)), 'to': str(TODAY)})
    assert r.data['mode'] == 'daily'
    assert r.data['results'] == [{'date': str(TODAY), 'status': 'late', 'present_periods': 1, 'total_periods': 1,
                                  'periods': []}]
    r = wd.admin.get(SUMMARY, {'student': str(s.id), 'from': str(TODAY - timedelta(days=2)), 'to': str(TODAY),
                               'include_empty': '1'})
    assert [d['status'] for d in r.data['results']] == ['no_record', 'no_record', 'late']


def test_day_summary_threshold_is_per_school(w):
    s = w.students[0]
    w.mark(s, w.periods[0], 'present')
    w.mark(s, w.periods[1], 'absent')
    q = {'student': str(s.id), 'from': str(TODAY), 'to': str(TODAY)}
    assert w.admin.get(SUMMARY, q).data['results'][0]['status'] == 'present'
    w.admin.patch(SETTINGS, {'daily_present_threshold_percent': 75}, format='json')
    assert w.admin.get(SUMMARY, q).data['results'][0]['status'] == 'partial'


def test_day_summary_access(w, org_b, make_client):
    s, other = w.students[0], w.students[1]
    w.mark(s, w.periods[0], 'present')
    q = {'student': str(s.id)}
    pc = _parent_for(w, make_client, s)
    assert pc.get(SUMMARY, q).status_code == 200
    assert pc.get(SUMMARY, {'student': str(other.id)}).status_code == 404         # not their child
    sc = make_client(w.org, 'student')
    make_student(w.org, w.section, user_profile=sc.profile)
    assert sc.get(SUMMARY, q).status_code == 404                                  # another student
    own = sc.profile.student_record
    assert sc.get(SUMMARY, {'student': str(own.id)}).status_code == 200
    assert w.teacher.get(SUMMARY, q).status_code == 200
    assert make_client(org_b, 'school_admin').get(SUMMARY, q).status_code == 404  # isolation
    assert w.admin.get(SUMMARY, {}).status_code == 400
    assert w.admin.get(SUMMARY, dict(q, **{'from': '2020-01-01', 'to': str(TODAY)})).status_code == 400  # too wide


def test_day_summary_respects_ended_guardian_link(w, make_client):
    from academics.models import StudentParent
    s = w.students[0]
    pc = make_client(w.org, 'parent')
    sp = link(s, make_parent(w.org, pc.profile))
    assert pc.get(SUMMARY, {'student': str(s.id)}).status_code == 200
    StudentParent.objects.filter(pk=sp.pk).update(portal_access=False)
    from academics.models_safety import students_of_parent_profile
    if not students_of_parent_profile(pc.profile).filter(id=s.id).exists():
        assert pc.get(SUMMARY, {'student': str(s.id)}).status_code == 404


# ------------------------------------------------------------------ absentees

def test_absentees_daily(wd):
    wd.daily(wd.students[0], 'absent')
    wd.daily(wd.students[1], 'present')
    wd.daily(wd.students[2], 'late')
    r = wd.admin.get(ABSENT, {'date': str(TODAY)})
    assert r.status_code == 200 and r.data['count'] == 1
    row = r.data['results'][0]
    assert row['student_id'] == str(wd.students[0].id) and row['period'] is None and row['status'] == 'absent'
    assert row['admission_number'] == wd.students[0].admission_number and row['section'] == wd.section.full_name
    assert wd.admin.get(ABSENT, {'date': str(TODAY), 'status': 'late'}).data['count'] == 1
    assert wd.admin.get(ABSENT, {'date': str(TODAY), 'status': 'bogus'}).status_code == 400
    assert wd.admin.get(ABSENT, {'date': str(TODAY), 'period': str(wd.periods[0].id)}).status_code == 400


def test_absentees_period_mode(w):
    p1, p2, _ = w.periods
    w.mark(w.students[0], p1, 'absent')
    w.mark(w.students[0], p2, 'present')
    w.mark(w.students[1], p1, 'absent')
    w.mark(w.students[1], p2, 'absent')
    r = w.admin.get(ABSENT, {'date': str(TODAY), 'period': str(p1.id)})
    assert r.data['count'] == 2 and {x['period'] for x in r.data['results']} == {str(p1.id)}
    # day level: only student 1 absent all marked periods; student 0 is present (50% >= 50)
    r = w.admin.get(ABSENT, {'date': str(TODAY)})
    assert [x['student_id'] for x in r.data['results']] == [str(w.students[1].id)]
    assert r.data['results'][0]['period'] is None
    assert w.admin.get(ABSENT, {'date': str(TODAY), 'section': str(w.section.id), 'status': 'absent'}).data['count'] == 1


def test_absentees_teacher_scope(w):
    w.daily(w.students[0], 'absent')
    stranger = Section.objects.create(grade=w.section.grade, name='Z', academic_year=w.year)
    s2 = make_student(w.org, stranger)
    Attendance.objects.create(student=s2, section=stranger, academic_year=w.year, date=TODAY, status='absent')
    assert w.admin.get(ABSENT, {'date': str(TODAY)}).data['count'] == 2
    mine = w.teacher.get(ABSENT, {'date': str(TODAY)})
    assert [x['student_id'] for x in mine.data['results']] == [str(w.students[0].id)]
    assert w.teacher.get(ABSENT, {'date': str(TODAY), 'section': str(stranger.id)}).status_code == 403


def test_absentees_roles_and_isolation(w, org_b, make_client):
    w.daily(w.students[0], 'absent')
    assert make_client(w.org, 'parent').get(ABSENT).status_code == 403
    assert make_client(org_b, 'school_admin').get(ABSENT, {'date': str(TODAY)}).data['count'] == 0


def test_absentees_csv_is_formula_safe(w):
    evil = w.students[0]
    evil.first_name = '=HYPERLINK("http://x")'
    evil.save()
    w.daily(evil, 'absent')
    r = w.admin.get(ABSENT, {'date': str(TODAY), 'format': 'csv'})
    assert r.status_code == 200 and r['Content-Type'].startswith('text/csv')
    rows = list(csv.reader(io.StringIO(r.content.decode())))
    assert rows[0][:3] == ['Student ID', 'Name', 'Admission No']
    assert rows[1][1].startswith("'=")


# ------------------------------------------------------------------ chronic absence

def _history(w, student, pattern, start=None):
    """pattern: list of statuses, oldest first, one per consecutive day ending yesterday."""
    end = TODAY - timedelta(days=1)
    for i, st in enumerate(pattern):
        d = end - timedelta(days=len(pattern) - 1 - i)
        w.daily(student, st, day=d)


def test_chronic_absence(wd):
    bad, good, few = wd.students[:3]
    _history(wd, bad, ['present'] * 4 + ['absent'] * 8)
    _history(wd, good, ['present'] * 12)
    _history(wd, few, ['absent'] * 5)                  # too few recorded days
    r = wd.admin.get(CHRONIC, {'from': str(TODAY - timedelta(days=20)), 'to': str(TODAY)})
    assert r.status_code == 200, r.content
    assert r.data['count'] == 1
    row = r.data['results'][0]
    assert row['student']['id'] == str(bad.id) and row['section']['id'] == str(wd.section.id)
    assert (row['days_recorded'], row['days_present'], row['days_absent']) == (12, 4, 8)
    assert row['percentage'] == 33.33 and row['consecutive_absent_days'] == 8
    # params
    assert wd.admin.get(CHRONIC, {'min_days': 3, 'threshold_percent': 10}).data['count'] == 1   # few: 0% < 10
    assert wd.admin.get(CHRONIC, {'min_days': 3, 'threshold_percent': 10, 'section': str(wd.section.id)}).data['count'] == 1
    assert wd.admin.get(CHRONIC, {'threshold_percent': 'x'}).status_code == 400


def test_chronic_absence_uses_derived_period_days(w):
    s = w.students[0]
    for i in range(1, 13):
        d = TODAY - timedelta(days=i)
        for p in w.periods:
            w.mark(s, p, 'absent' if i > 4 else 'present', day=d)
    r = w.admin.get(CHRONIC, {})
    assert r.data['count'] == 1 and r.data['results'][0]['days_recorded'] == 12
    assert r.data['results'][0]['days_present'] == 4


def test_chronic_absence_scope(wd, org_b, make_client):
    s = wd.students[0]
    _history(wd, s, ['absent'] * 12)
    assert wd.teacher.get(CHRONIC).data['count'] == 0                      # not the class teacher
    wd.section.class_teacher = wd.teacher.profile
    wd.section.save()
    assert wd.teacher.get(CHRONIC).data['count'] == 1
    assert wd.other.get(CHRONIC, {'section': str(wd.section.id)}).status_code == 403
    assert make_client(wd.org, 'parent').get(CHRONIC).status_code == 403
    assert make_client(org_b, 'school_admin').get(CHRONIC).data['count'] == 0


# ------------------------------------------------------------------ readers agree in both modes

def _fixture_marks(w):
    """student0 present all day, 1 absent all day, 2 partial (1 of 3), 3 not marked. Daily twin below."""
    p1, p2, p3 = w.periods
    s0, s1, s2, _s3 = w.students
    for p in w.periods:
        w.mark(s0, p, 'present')
        w.mark(s1, p, 'absent')
    w.mark(s2, p1, 'present')
    w.mark(s2, p2, 'absent')
    w.mark(s2, p3, 'absent')


def _daily_twin(wd):
    s0, s1, s2, _ = wd.students
    wd.daily(s0, 'present')
    wd.daily(s1, 'absent')
    wd.daily(s2, 'absent')


def test_analytics_agree_in_both_modes(w, wd):
    _fixture_marks(w)
    r = w.admin.get('/academics/attendance/analytics/daily/', {'date': str(TODAY)})
    assert r.data['total_students'] == 3 and r.data['mode'] == 'period'
    assert r.data['status_distribution'] == {'present': 1, 'absent': 1, 'partial': 1}
    assert r.data['attendance_percentage'] == 33.33
    _daily_twin(wd)
    rd = wd.admin.get('/academics/attendance/analytics/daily/', {'date': str(TODAY)})
    assert rd.data['total_students'] == 3 and rd.data['status_distribution'] == {'present': 1, 'absent': 2}
    assert rd.data['attendance_percentage'] == r.data['attendance_percentage']


def test_analytics_other_endpoints_period_mode(w):
    _fixture_marks(w)
    c = w.admin
    wk = c.get('/academics/attendance/analytics/weekly/', {'date': str(TODAY)}).data
    assert wk['total_records'] == 3
    mo = c.get('/academics/attendance/analytics/monthly/', {'month': TODAY.month, 'year': TODAY.year}).data
    assert mo['total_records'] == 3
    cw = c.get('/academics/attendance/analytics/class-wise/', {'date_from': str(TODAY), 'date_to': str(TODAY)}).data
    assert cw['classes'][0]['total_records'] == 3 and cw['classes'][0]['present'] == 1
    st = c.get(f'/academics/attendance/analytics/student/{w.students[2].id}/').data
    assert st['total_days'] == 1 and st['partial_days'] == 1 and st['mode'] == 'period'
    low = c.get('/academics/attendance/analytics/low-attendance/', {'threshold': 50}).data
    assert {x['student_name'] for x in low['students']} == {w.students[1].full_name, w.students[2].full_name}
    by_class = c.get('/academics/attendance/by-class/', {'class_id': str(w.section.id), 'date': str(TODAY)}).data
    st_by = {x['student_id']: x['status'] for x in by_class['students']}
    assert st_by[str(w.students[0].id)] == 'present' and st_by[str(w.students[2].id)] == 'partial'
    assert st_by[str(w.students[3].id)] is None
    one = c.get('/academics/attendance/by-class/', {'class_id': str(w.section.id), 'date': str(TODAY),
                                                    'period_id': str(w.periods[0].id)}).data
    assert {x['student_id']: x['status'] for x in one['students']}[str(w.students[2].id)] == 'present'


def test_report_views_agree_in_both_modes(w, wd):
    _fixture_marks(w)
    _daily_twin(wd)
    for world, expected_partial in ((w, 1), (wd, 0)):
        daily = world.admin.get('/reports/attendance-reports/daily_report/', {'date': str(TODAY)}).data
        statuses = sorted(r['status'] for r in daily['results'])
        assert len(statuses) == 3
        assert statuses.count('partial') == expected_partial
        assert statuses.count('present') == 1
        month = world.admin.get('/reports/attendance-reports/monthly_summary/', {'month': TODAY.strftime('%Y-%m')}).data
        assert month['count'] == 3 and month['working_days'] == 1
        hist = world.admin.get(f'/reports/attendance-reports/{world.students[2].id}/student_attendance/').data
        assert hist['count'] == 1
        prof = world.admin.get(f'/reports/student-reports/{world.students[0].id}/student_profile/').data
        assert prof['attendance_summary']['total_days'] == 1 and prof['attendance_summary']['present_days'] == 1
        alerts = world.admin.get('/reports/attendance-reports/low_attendance_alerts/', {'threshold': 50}).data
        assert alerts['count'] == 2                              # the absent student and the partial/absent one


def test_parent_dashboard_agrees_in_both_modes(w, wd, make_client):
    _fixture_marks(w)
    _daily_twin(wd)
    for world, absent_days in ((w, 1), (wd, 1)):
        stu = world.students[1]
        pc = _parent_for(world, make_client, stu)
        d = pc.get(f'/academics/parent-dashboard/attendance/{stu.id}/', {'month': TODAY.month}).data
        assert d['summary']['total_days'] == 1 and d['summary']['absent'] == absent_days
        assert d['records'] == [{'date': str(TODAY), 'status': 'absent'}]
        assert len(d['recent_absences']) == 1
    stu = w.students[2]
    pc = _parent_for(w, make_client, stu)
    d = pc.get(f'/academics/parent-dashboard/attendance/{stu.id}/', {'month': TODAY.month}).data
    assert d['records'] == [{'date': str(TODAY), 'status': 'partial'}] and d['summary']['total_days'] == 1
    dash = pc.get(f'/academics/parent-dashboard/dashboard/{stu.id}/').data
    assert dash['attendance']['total_days'] == 1 and dash['attendance']['present_days'] == 0


def test_student_portal_home_and_achievements(org_a, org_b, make_client):
    for org, mode in ((org_a, 'period'), (org_b, 'daily')):
        world = World(org, make_client, mode)
        stu = world.students[0]
        sc = make_client(org, 'student')
        stu.user_profile = sc.profile
        stu.save()
        # 10 completed past days, all present; period mode = 3 periods per day
        for i in range(40, 50):
            day = TODAY - timedelta(days=i)
            if mode == 'period':
                for p in world.periods:
                    world.mark(stu, p, 'present', day=day)
            else:
                world.daily(stu, 'present', day=day)
        r = sc.get('/academics/student-portal/home/')
        assert r.status_code == 200, r.content
        att = r.data['attendance']
        assert att['mode'] == mode
        total_recent = [d for d in att['last_5_days']]
        assert len(total_recent) == 5 and all(d['status'] == 'present' for d in total_recent)
        ach = sc.get('/academics/student-portal/achievements/').data
        keys = {i['type'] for i in ach['achievements']}
        assert 'attendance_95' in keys, (mode, ach)


def test_principal_today_period_mode(w):
    p1, p2, p3 = w.periods
    s0, s1, s2, s3 = w.students
    for p in (p1, p2):                       # P3 never marked
        w.mark(s0, p, 'present')
        w.mark(s1, p, 'absent')
        w.mark(s2, p, 'present' if p is p1 else 'absent')
    d = w.admin.get('/reports/dashboard/principal_today/').data['attendance']['students']
    assert d['mode'] == 'period'
    row = d['by_section'][0]
    assert (row['present'], row['absent'], row['partial'], row['not_marked']) == (2, 1, 0, 1)  # s2: 1/2 present = present
    assert row['missing_periods'] == 1 and row['marked'] is False
    if TODAY.weekday() != 6:
        assert [x['section_id'] for x in d['sections_not_marked']] == [str(w.section.id)]
        assert d['sections_not_marked'][0]['missing_periods'] == 1
    w.mark(s0, p3, 'present')
    d = w.admin.get('/reports/dashboard/principal_today/').data['attendance']['students']
    assert d['sections_not_marked'] == [] and d['by_section'][0]['missing_periods'] == 0


def test_principal_today_daily_mode_unchanged(wd):
    wd.daily(wd.students[0], 'present')
    wd.daily(wd.students[1], 'absent')
    d = wd.admin.get('/reports/dashboard/principal_today/').data['attendance']['students']
    assert d['mode'] == 'daily'
    assert (d['present'], d['absent'], d['not_marked']) == (1, 1, 2)
    assert 'missing_periods' not in d['by_section'][0]


def test_teacher_dashboard_tasks_in_period_mode(w):
    r = w.teacher.get('/reports/dashboard/teacher_dashboard/')
    assert r.status_code == 200, r.content
    tasks = [t for t in r.data['tasks'] if t['task_type'] == 'attendance']
    assert len(tasks) == 2                                   # P1 and P2
    w.mark(w.students[0], w.periods[0], 'present')
    tasks = [t for t in w.teacher.get('/reports/dashboard/teacher_dashboard/').data['tasks']
             if t['task_type'] == 'attendance']
    assert len(tasks) == 1


# ------------------------------------------------------------------ notifications

def test_one_absence_notice_per_student_per_day_in_period_mode(w):
    with mock.patch('notifications.signals.FCMService') as fcm, \
            mock.patch('notifications.signals.get_parent_device_tokens', return_value=['tok']), \
            mock.patch('notifications.signals.send_absence_notification',
                       return_value={'success_count': 1}) as send:
        fcm.is_available.return_value = True
        AttendanceSettings.all_objects.filter(organization=w.org).update(notify_parents_on_absent=True)
        s = w.students[0]
        for p in w.periods:
            w.admin.post(BULK, w.body(p, 'absent', students=[s]), format='json')
        assert send.call_count == 1
        other = w.students[1]
        w.admin.post(BULK, w.body(w.periods[0], 'absent', students=[other]), format='json')
        assert send.call_count == 2


def test_daily_absence_notice_unchanged(wd):
    with mock.patch('notifications.signals.FCMService') as fcm, \
            mock.patch('notifications.signals.get_parent_device_tokens', return_value=['tok']), \
            mock.patch('notifications.signals.send_absence_notification',
                       return_value={'success_count': 1}) as send:
        fcm.is_available.return_value = True
        AttendanceSettings.all_objects.filter(organization=wd.org).update(notify_parents_on_absent=True)
        wd.admin.post(BULK, wd.body(status='absent', students=wd.students[:2]), format='json')
        assert send.call_count == 2


# ------------------------------------------------------------------ onboarding

SIGNUP = {
    'first_name': 'A', 'last_name': 'B', 'email': 'p@school.example', 'username': 'prin1',
    'password': 'Str0ng!Passw0rd-xyz', 'organization_name': 'Sun School', 'slug': 'sun-school',
    'school_name': 'Sun School', 'address_line1': 'Road 1', 'city': 'Pune', 'state': 'MH', 'postal_code': '411001',
}


@pytest.mark.parametrize('extra,expected', [({}, 'daily'), ({'attendance_mode': 'daily'}, 'daily'),
                                            ({'attendance_mode': 'period'}, 'period')])
def test_signup_creates_attendance_settings(anon_client, extra, expected):
    r = anon_client.post('/tenants/signup/', {**SIGNUP, **extra}, format='json')
    assert r.status_code == 201, r.content
    org = Organization.objects.get(slug='sun-school')
    assert AttendanceSettings.all_objects.get(organization=org).mode == expected


def test_signup_rejects_unknown_mode(anon_client):
    r = anon_client.post('/tenants/signup/', {**SIGNUP, 'attendance_mode': 'hourly'}, format='json')
    assert r.status_code == 400
    assert not Organization.objects.filter(slug='sun-school').exists()


@pytest.mark.parametrize('flags,expected', [([], 'daily'), (['--attendance-mode', 'period'], 'period')])
def test_bootstrap_school_attendance_mode(db, flags, expected):
    call_command('bootstrap_school', '--name', 'Moon School', '--slug', 'moon', '--admin-username', 'moon-admin',
                 '--admin-email', 'a@moon.example', *flags, stdout=io.StringIO())
    assert AttendanceSettings.all_objects.get(organization__slug='moon').mode == expected


def test_bootstrap_reuse_keeps_chosen_mode(db):
    args = ['--name', 'Moon', '--slug', 'moon', '--admin-username', 'moon-admin', '--admin-email', 'a@moon.example']
    call_command('bootstrap_school', *args, '--attendance-mode', 'period', stdout=io.StringIO())
    call_command('bootstrap_school', *args, '--reuse', stdout=io.StringIO())
    assert AttendanceSettings.all_objects.get(organization__slug='moon').mode == 'period'


def test_seed_e2e_users_modes(db, settings):
    settings.DEBUG = True
    out = io.StringIO()
    call_command('seed_e2e_users', stdout=out)
    assert AttendanceSettings.all_objects.get(organization__slug='e2e-school').mode == 'daily'
    call_command('seed_e2e_users', '--attendance-mode', 'period', stdout=out)
    assert AttendanceSettings.all_objects.get(organization__slug='e2e-school').mode == 'period'
    call_command('seed_e2e_users', stdout=out)                     # re-run leaves the chosen mode alone
    assert AttendanceSettings.all_objects.get(organization__slug='e2e-school').mode == 'period'


def test_demo_seed_uses_daily_mode():
    import inspect
    from tenants import demo_seed
    assert "mode='daily'" in inspect.getsource(demo_seed)


# ------------------------------------------------------------------ query ceilings

def test_query_ceilings_period_mode(w, django_assert_max_num_queries, make_client):
    for p in w.periods:
        for s in w.students:
            w.mark(s, p, 'present')
    SubstitutionEntry.objects.create(original_entry=w.entries[2], substitute_teacher=w.t_emp, date=TODAY,
                                     reason='x', status='approved')
    with django_assert_max_num_queries(20):
        assert w.teacher.get(MINE, {'date': str(TODAY)}).status_code == 200
    pc = _parent_for(w, make_client, w.students[0])
    with django_assert_max_num_queries(20):
        assert pc.get(SUMMARY, {'student': str(w.students[0].id)}).status_code == 200
    with django_assert_max_num_queries(45):
        assert w.admin.get('/reports/dashboard/principal_today/').status_code == 200


# ------------------------------------------------------------------ migration on existing rows

@pytest.mark.django_db(transaction=True)
def test_migration_keeps_existing_rows_as_daily_records():
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    executor = MigrationExecutor(connection)
    # tenants goes back too: later tenants columns (school locale) have no database default, so an old-state row needs the old table.
    targets = [('academics', '0027_guardian_safety_alerts_soft_delete'), ('tenants', '0011_invoice_snapshot')]
    executor.migrate(targets)
    old = executor.loader.project_state(targets).apps
    try:
        Org = old.get_model('tenants', 'Organization')
        org = Org.objects.create(name='Old School', slug='old-school', email='o@x.com')
        Year = old.get_model('academics', 'AcademicYear')
        year = Year.objects.create(organization=org, name='Y', start_date=TODAY, end_date=TODAY, is_current=True)
        Grade_ = old.get_model('academics', 'Grade')
        sec = old.get_model('academics', 'Section').objects.create(
            grade=Grade_.objects.create(number=1, name='G', academic_year=year), name='A', academic_year=year)
        Stu = old.get_model('academics', 'Student')
        stu = Stu.objects.create(
            organization=org, current_section=sec, academic_year=year, admission_number='A1', roll_number='1',
            first_name='O', last_name='S', date_of_birth=TODAY, gender='male', address_line1='x', city='c',
            state='s', postal_code='1', admission_date=TODAY, status='active')
        Att = old.get_model('academics', 'Attendance')
        Att.objects.create(student=stu, section=sec, academic_year=year, date=TODAY, status='absent')
        old.get_model('academics', 'AttendanceSettings').objects.create(organization=org)
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        row = Attendance.objects.get(student_id=stu.id)
        assert row.period_id is None and row.status == 'absent'
        s = AttendanceSettings.all_objects.get(organization_id=org.id)
        assert s.mode == 'daily' and s.daily_present_threshold_percent == 50 and s.mode_changed_at is None
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
