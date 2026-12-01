"""Mobile exam screens: publishing a single exam result and the roll number on result rows."""
from academics.models import ExamResult

from .acad_helpers import make_exam_type, make_section, make_student


def _result(org):
    section = make_section(org)
    st = make_student(org, section, roll='7')
    et = make_exam_type(org)
    return ExamResult.objects.create(student=st, exam_type=et, academic_year=section.academic_year,
                                     section=section)


def test_publish_single_result_staff(org_a, make_client):
    res = _result(org_a)
    c = make_client(org_a, 'school_staff')
    r = c.post(f'/academics/exam-results/{res.id}/publish/')
    assert r.status_code == 200, r.content
    assert r.data['is_published'] is True and r.data['published_at']
    assert r.data['student_roll_number'] == '7'
    res.refresh_from_db()
    assert res.is_published and res.published_at


def test_publish_single_result_other_school_404(org_a, org_b, make_client):
    res = _result(org_b)
    r = make_client(org_a, 'school_admin').post(f'/academics/exam-results/{res.id}/publish/')
    assert r.status_code == 404
    res.refresh_from_db()
    assert res.is_published is False


def test_publish_single_result_students_and_parents_forbidden(org_a, make_client):
    res = _result(org_a)
    for role in ('student', 'parent'):
        assert make_client(org_a, role).post(f'/academics/exam-results/{res.id}/publish/').status_code == 403
    res.refresh_from_db()
    assert res.is_published is False
