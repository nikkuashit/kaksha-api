from datetime import date, timedelta
from decimal import Decimal

from academics.models import Exam, ExamType, StudentMark, StudentParent
from .acad_people_helpers import *  # noqa

URL = '/academics/student-marks/my-children-results/'


def _mk_exam(student, published, code):
    et = ExamType.all_objects.create(organization=student.organization, name=f'T{code}', code=code)
    exam = Exam.objects.create(
        name=f'Exam {code}', exam_type=et, subject=make_subject(student.organization),
        section=student.current_section, academic_year=student.academic_year,
        exam_date=date(2026, 1, 10), max_marks=100, passing_marks=33, is_published=published)
    StudentMark.objects.create(exam=exam, student=student, marks_obtained=Decimal('80'), status='submitted')
    return exam


def _family(org, make_client):
    pc = make_client(org, 'parent')
    par = make_parent(org, profile=pc.profile)
    child = make_student(org)
    link(child, par)
    return pc, par, child


def test_parent_sees_own_child_published_only(org_a, make_client):
    pc, par, child = _family(org_a, make_client)
    _mk_exam(child, True, 'P1')
    _mk_exam(child, False, 'U1')
    r = pc.get(URL, {'academic_year_id': str(child.academic_year_id)})
    assert r.status_code == 200, r.data
    assert len(r.data) == 1
    row = r.data[0]
    assert row['student_id'] == str(child.id)
    assert row['total_exams'] == 1 and row['completed_exams'] == 1
    assert row['overall_percentage'] == 80.0
    assert row['overall_grade']
    assert row['latest_exam_date'] == '2026-01-10'
    assert set(row) == {'student_id', 'student_name', 'roll_number', 'class_name', 'overall_percentage',
                        'overall_grade', 'latest_exam_date', 'total_exams', 'completed_exams'}


def test_child_without_published_results_still_listed_with_zero(org_a, make_client):
    pc, par, child = _family(org_a, make_client)
    _mk_exam(child, False, 'U2')
    r = pc.get(URL)
    assert r.status_code == 200
    assert r.data[0]['total_exams'] == 0 and r.data[0]['overall_grade'] is None


def test_other_parents_child_excluded(org_a, make_client):
    pc, par, child = _family(org_a, make_client)
    other = make_student(org_a)
    link(other, make_parent(org_a))
    _mk_exam(other, True, 'P3')
    r = pc.get(URL)
    assert [x['student_id'] for x in r.data] == [str(child.id)]


def test_other_tenant_excluded(org_a, org_b, make_client):
    pc, par, child = _family(org_a, make_client)
    foreign = make_student(org_b)
    link(foreign, par)
    _mk_exam(foreign, True, 'P4')
    r = pc.get(URL)
    assert [x['student_id'] for x in r.data] == [str(child.id)]


def test_ended_link_excluded(org_a, make_client):
    pc, par, child = _family(org_a, make_client)
    StudentParent.objects.filter(student=child).update(end_date=date.today() - timedelta(days=1))
    assert pc.get(URL).data == []


def test_academic_year_filter_and_invalid(org_a, make_client):
    pc, par, child = _family(org_a, make_client)
    _mk_exam(child, True, 'P5')
    other_year = make_year(org_a, current=False)
    assert pc.get(URL, {'academic_year_id': str(other_year.id)}).data[0]['total_exams'] == 0
    assert pc.get(URL, {'academic_year_id': 'nope'}).status_code == 400


def test_staff_and_student_roles_unchanged(org_a, make_client):
    make_student(org_a)
    for role in ('school_admin', 'school_staff', 'student'):
        assert make_client(org_a, role).get(URL).status_code == 403
    staff = make_client(org_a, 'school_staff')
    assert staff.get('/academics/student-marks/').status_code == 200
