"""Server errors found by the read-only endpoint sweep (deploy/smoke_sweep.py)."""
from datetime import date

from academics.models import AcademicYear
from timetable.models import TimetableTemplate


def test_verify_certificate_without_a_code_is_a_clear_400_not_a_crash(anon_client):
    r = anon_client.get('/certificates/verify/')
    assert r.status_code == 400
    assert 'verification code' in r.json()['detail']


def test_verify_certificate_with_an_unknown_code_is_still_a_normal_answer(anon_client):
    assert anon_client.get('/certificates/verify/not-a-real-code/').status_code in (200, 404)


def test_my_schedule_for_a_teacher_without_a_template_is_404_not_a_crash(org_a, make_client):
    teacher = make_client(org_a, 'school_staff')        # gets an EmployeeProfile automatically
    r = teacher.get('/timetable/entries/my_schedule/')
    assert r.status_code == 404
    assert 'template' in r.json()['error'].lower()


def test_my_schedule_returns_the_teachers_schedule(org_a, make_client):
    year = AcademicYear.all_objects.create(
        organization=org_a, name='2026-27', start_date=date(2026, 4, 1), end_date=date(2027, 3, 31), is_current=True)
    TimetableTemplate.objects.create(name='Default', academic_year=year, is_default=True, is_active=True)
    teacher = make_client(org_a, 'school_staff')
    r = teacher.get('/timetable/entries/my_schedule/')
    assert r.status_code == 200, r.content
    body = r.json()
    assert body['total_periods'] == 0 and body['schedule'] == []
    assert body['teacher_id']


def test_my_schedule_for_a_user_without_an_employee_profile_is_404(org_a, make_client):
    parent = make_client(org_a, 'parent')
    assert parent.get('/timetable/entries/my_schedule/').status_code in (403, 404)
