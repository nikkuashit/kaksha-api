"""leave_covers, the notification-hub checker and the attendance `on_leave` flag."""
from datetime import time

import pytest
from django.utils import timezone

from academics.models import Attendance, AttendanceSettings
from notifications.hub import clock
from notifications.hub.leave import _checkers, has_approved_leave
from notifications.models import NotificationEvent
from student_leave.services import approved_leave_checker, covered_student_ids, leave_covers
from tests.bugfix.acad_people_helpers import make_student
from tests.notifications_hub.conftest import NOW, enable_hub, hub_env, tick  # noqa: F401
from tests.student_leave.conftest import URL, today_plus

pytestmark = pytest.mark.django_db


# ---- leave_covers -------------------------------------------------------------------------
def test_leave_covers_boundaries_and_status(school):
    school.leave(frm=2, to=4, status='approved')
    s = school.student
    assert not leave_covers(s, today_plus(1))
    assert all(leave_covers(s, today_plus(i)) for i in (2, 3, 4))
    assert not leave_covers(s, today_plus(5))
    assert leave_covers(s.pk, today_plus(3))          # an id works too


@pytest.mark.parametrize('status', ['pending', 'rejected', 'cancelled'])
def test_only_approved_covers(school, status):
    school.leave(frm=1, status=status)
    assert not leave_covers(school.student, today_plus(1))


def test_other_student_and_other_school_not_covered(school, school_b):
    other = make_student(school.org, school.section)
    school.leave(frm=1, status='approved')
    assert not leave_covers(other, today_plus(1))
    assert not leave_covers(school_b.student, today_plus(1))


def test_half_day_counts_as_covered(school):
    school.leave(frm=1, status='approved', half_day=True, session='morning')
    assert leave_covers(school.student, today_plus(1))


def test_covered_student_ids_is_one_query(school, django_assert_num_queries):
    ids = [make_student(school.org, school.section) for _ in range(5)]
    school.leave(student=ids[0], frm=1, status='approved')
    with django_assert_num_queries(1):
        got = covered_student_ids(school.org, today_plus(1), [s.pk for s in ids])
    assert got == {str(ids[0].pk)}


# ---- hub checker --------------------------------------------------------------------------
def test_checker_is_registered_once():
    assert approved_leave_checker in _checkers
    from django.apps import apps
    apps.get_app_config('student_leave').ready()
    assert _checkers.count(approved_leave_checker) == 1


def test_has_approved_leave_goes_through_the_registered_checker(school):
    school.leave(frm=0, status='approved')
    assert has_approved_leave(school.student, today_plus(0)) is True
    assert has_approved_leave(school.student, today_plus(1)) is False


@pytest.fixture
def hub_school(school):
    enable_hub(school.org)
    AttendanceSettings.all_objects.update_or_create(
        organization=school.org, defaults={'notify_parents_on_absent': True})
    school.guardian(is_emergency_contact=True)
    return school


def mark_absent(school):
    return Attendance.objects.create(student=school.student, section=school.section,
                                     academic_year=school.section.academic_year, date=timezone.localdate(),
                                     status='absent')


def test_absence_without_leave_is_critical(hub_school):
    mark_absent(hub_school)
    ev = NotificationEvent.all_objects.get()
    assert ev.event_type == 'child_absent_no_leave' and ev.severity == 5


def test_absence_with_approved_leave_is_informational(hub_school):
    hub_school.leave(frm=0, status='approved')
    mark_absent(hub_school)
    ev = NotificationEvent.all_objects.get()
    assert ev.event_type == 'child_absent_with_leave_info' and ev.severity == 2
    tick()
    tick(3600 * 30)
    from tests.notifications_hub.conftest import sent
    assert not sent('voice')


def test_absence_with_pending_leave_is_still_critical(hub_school):
    hub_school.leave(frm=0, status='pending')
    mark_absent(hub_school)
    assert NotificationEvent.all_objects.get().event_type == 'child_absent_no_leave'


def test_absence_after_leave_was_cancelled_is_critical(hub_school):
    req = hub_school.leave(frm=0, status='approved')
    req.status = 'cancelled'
    req.save()
    mark_absent(hub_school)
    assert NotificationEvent.all_objects.get().event_type == 'child_absent_no_leave'


def test_hub_off_behaves_as_before(school):
    """No hub, no events: the legacy path never asks about leave and nothing is published."""
    AttendanceSettings.all_objects.update_or_create(
        organization=school.org, defaults={'notify_parents_on_absent': True})
    school.guardian()
    school.leave(frm=0, status='approved')
    mark_absent(school)
    assert not NotificationEvent.all_objects.exists()
    from notifications.models import Notification
    assert Notification.objects.filter(event_type='attendance_absent').count() == 1


# ---- attendance roster flag ---------------------------------------------------------------
def test_by_class_roster_has_on_leave(school):
    other = make_student(school.org, school.section)
    school.leave(frm=0, status='approved')
    school.leave(student=other, frm=0, status='pending')
    r = school.teacher.get('/academics/attendance/by-class/',
                           {'class_id': str(school.section.pk), 'date': today_plus(0).isoformat()})
    assert r.status_code == 200, r.content
    flags = {s['student_id']: s['on_leave'] for s in r.json()['students']}
    assert flags == {str(school.student.pk): True, str(other.pk): False}
    r = school.teacher.get('/academics/attendance/by-class/',
                           {'class_id': str(school.section.pk), 'date': today_plus(1).isoformat()})
    assert not any(s['on_leave'] for s in r.json()['students'])


def test_by_class_bad_date_does_not_crash_the_flag(school):
    r = school.teacher.get('/academics/attendance/by-class/',
                           {'class_id': str(school.section.pk), 'date': '2026-13-45'})
    assert r.status_code != 500


def test_roster_flag_does_not_touch_marks(school):
    school.leave(frm=0, status='approved')
    mark_absent(school)
    r = school.teacher.get('/academics/attendance/by-class/',
                           {'class_id': str(school.section.pk), 'date': today_plus(0).isoformat()})
    row = r.json()['students'][0]
    assert row['status'] == 'absent' and row['on_leave'] is True


def test_period_roster_and_absentees_flag(school):
    from timetable.models import Period
    school.leave(frm=0, status='approved')
    AttendanceSettings.all_objects.update_or_create(organization=school.org, defaults={'mode': 'period'})
    period = Period.all_objects.create(organization=school.org, name='P1', start_time=time(9), end_time=time(10),
                                       display_order=1)
    r = school.admin.get('/academics/attendance/period-roster/', {
        'section': str(school.section.pk), 'date': today_plus(0).isoformat(), 'period': str(period.pk)})
    assert r.status_code == 200, r.content
    assert r.json()['students'][0]['on_leave'] is True
    Attendance.objects.create(student=school.student, section=school.section, period=period,
                              academic_year=school.section.academic_year, date=today_plus(0), status='absent')
    r = school.admin.get('/academics/attendance/absentees/', {'date': today_plus(0).isoformat()})
    assert r.status_code == 200 and r.json()['results'][0]['on_leave'] is True
    assert r.json()['results'][0]['status'] == 'absent'
