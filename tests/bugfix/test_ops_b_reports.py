from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from academics.models import AcademicYear, Attendance, Grade, GradeType, Section
from reports.models import ReportCard, ReportCardTemplate
from .ops_b_helpers import link_parent, make_student

URL = '/reports/'


def _year(org, name='2025-26'):
    return AcademicYear.all_objects.create(
        organization=org, name=name, start_date='2025-04-01', end_date='2026-03-31', status='active', is_current=True)


def _section(org, year, number=5, name='A'):
    gt = GradeType.all_objects.create(organization=org, number=number, name=f'Class {number}',
                                      short_name=str(number), category='primary')
    grade = Grade.objects.create(grade_type=gt, number=number, name=f'Class {number}', academic_year=year)
    return Section.objects.create(grade=grade, name=name, academic_year=year)


def _template(org):
    return ReportCardTemplate.all_objects.create(organization=org, name='T', is_default=True, is_active=True)


@pytest.mark.django_db
@pytest.mark.parametrize('role', ['student', 'parent', 'driver'])
def test_report_endpoints_denied_to_non_staff(org_a, make_client, role):
    c = make_client(org_a, role)
    for path in ('fee-reports/defaulters_list/', 'student-reports/student_list/', 'dashboard/admin_dashboard/',
                 'attendance-reports/daily_report/', 'academic-reports/subject_analysis/', 'dashboard/quick_stats/',
                 'templates/', 'generated/', 'report-card-templates/'):
        assert c.get(URL + path).status_code == 403, path


@pytest.mark.django_db
def test_staff_vs_admin_report_matrix(org_a, make_client):
    staff = make_client(org_a, 'school_staff')
    admin = make_client(org_a, 'school_admin')
    assert staff.get(URL + 'student-reports/student_list/').status_code == 200
    assert staff.get(URL + 'fee-reports/defaulters_list/').status_code == 403
    assert staff.get(URL + 'dashboard/admin_dashboard/').status_code == 403
    assert admin.get(URL + 'fee-reports/defaulters_list/').status_code == 200
    for path in ('collection_summary', 'pending_fees', 'payment_history'):
        assert admin.get(f'{URL}fee-reports/{path}/').status_code == 200, path
    assert admin.get(URL + 'dashboard/admin_dashboard/').status_code == 200


@pytest.mark.django_db
def test_admin_dashboard_and_lists_isolated(org_a, org_b, make_client):
    for _ in range(3):
        make_student(org_b)
    make_student(org_a)
    admin_a = make_client(org_a, 'school_admin')
    make_client(org_b, 'school_staff')
    d = admin_a.get(URL + 'dashboard/admin_dashboard/').json()
    assert d['total_students'] == 1
    assert d['total_staff'] == 0
    rows = admin_a.get(URL + 'student-reports/student_list/').json()
    assert rows['count'] == 1
    sb = make_student(org_b)
    assert admin_a.get(f'{URL}student-reports/{sb.id}/student_profile/').status_code == 404
    assert admin_a.get(f'{URL}attendance-reports/{sb.id}/student_attendance/').status_code == 404


@pytest.mark.django_db
def test_generate_publish_roles_and_foreign_ids(org_a, org_b, make_client):
    year = _year(org_a)
    section = _section(org_a, year)
    stu = make_student(org_a, current_section=section, academic_year=year)
    tpl = _template(org_a)
    from academics.models import ExamType
    et = ExamType.all_objects.create(organization=org_a, name='Term 1', code='T1', default_max_marks=Decimal('100'))
    payload = {'student_id': str(stu.id), 'academic_year_id': str(year.id), 'term': 'Term 1',
               'exam_type_ids': [str(et.id)]}
    for role in ('parent', 'student'):
        c = make_client(org_a, role)
        assert c.post(URL + 'report-cards/generate/', payload, format='json').status_code == 403
    admin = make_client(org_a, 'school_admin')
    r = admin.post(URL + 'report-cards/generate/', payload, format='json')
    assert r.status_code == 201, r.content
    rc_id = r.json()['report_cards'][0]['id']
    parent = make_client(org_a, 'parent')
    link_parent(parent, org_a, stu)
    assert parent.post(f'{URL}report-cards/{rc_id}/publish/').status_code == 403
    assert admin.post(f'{URL}report-cards/{rc_id}/publish/').status_code == 200
    # unknown / foreign ids -> 404
    other_year = _year(org_b, 'x')
    bad = {**payload, 'academic_year_id': str(other_year.id)}
    assert admin.post(URL + 'report-cards/generate/', bad, format='json').status_code == 404
    foreign_student = make_student(org_b)
    bad = {**payload, 'student_id': str(foreign_student.id)}
    assert admin.post(URL + 'report-cards/generate/', bad, format='json').status_code == 404
    # other school's admin cannot see the report card
    admin_b = make_client(org_b, 'school_admin')
    assert admin_b.get(f'{URL}report-cards/{rc_id}/').status_code == 404


@pytest.mark.django_db
def test_report_card_visibility_parent_student(org_a, make_client):
    year = _year(org_a)
    section = _section(org_a, year)
    child, other = make_student(org_a), make_student(org_a)
    tpl = _template(org_a)
    rc_child = ReportCard.objects.create(student=child, academic_year=year, section=section, term='T1', template=tpl)
    rc_other = ReportCard.objects.create(student=other, academic_year=year, section=section, term='T1', template=tpl,
                                         is_published=True)
    parent = make_client(org_a, 'parent')
    link_parent(parent, org_a, child)

    def ids(c):
        body = c.get(URL + 'report-cards/').json()
        rows = body['results'] if isinstance(body, dict) else body
        return {r['id'] for r in rows}

    assert ids(parent) == set()                      # own child's card is unpublished
    rc_child.publish()
    assert ids(parent) == {str(rc_child.id)}         # never the other child's
    # a student sees only their own published card
    student = make_client(org_a, 'student')
    from academics.models import Student
    child.user_profile = student.profile
    child.save()
    assert ids(student) == {str(rc_child.id)}
    rc_child.unpublish()
    assert ids(student) == set()


@pytest.mark.django_db
def test_monthly_summary_query_count_is_constant(org_a, make_client):
    year = _year(org_a)
    admin = make_client(org_a, 'school_admin')
    sections = [_section(org_a, year, 5, 'A'), _section(org_a, year, 6, 'A')]
    today = date.today()

    def add_students(n):
        for sec in sections:
            for _ in range(n):
                s = make_student(org_a, current_section=sec, academic_year=year)
                for d in range(3):
                    Attendance.objects.create(student=s, section=sec, academic_year=year,
                                              date=today.replace(day=1) + timedelta(days=d),
                                              status='present' if d else 'absent')

    month = today.strftime('%Y-%m')
    add_students(2)

    def run():
        with CaptureQueriesContext(connection) as ctx:
            r = admin.get(URL + 'attendance-reports/monthly_summary/', {'month': month})
            assert r.status_code == 200
        return r.json(), len(ctx)

    body_small, q_small = run()
    add_students(13)  # 2 sections x 15 students
    body_big, q_big = run()
    assert body_small['count'] == 4 and body_big['count'] == 30
    assert q_big == q_small, (q_small, q_big)
    row = body_big['results'][0]
    assert row['total_days'] == 3 and row['present_days'] == 2 and row['absent_days'] == 1
    assert row['attendance_percentage'] == 66.67

    # low attendance + dashboard are also constant in queries
    with CaptureQueriesContext(connection) as ctx_a:
        r = admin.get(URL + 'attendance-reports/low_attendance_alerts/', {'threshold': 90})
    assert r.status_code == 200 and r.json()['count'] == 30
    assert r.json()['results'][0]['absent_days'] == 1
    assert len(ctx_a) < 15
