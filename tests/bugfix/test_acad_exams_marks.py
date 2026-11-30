"""Exams, marks, results, report cards (API-ACAD-EXM/MRK/RES/RPT)."""
from decimal import Decimal

import pytest

from academics.models import (
    Exam, ExamResult, GradingScale, GradeRange, GradingSystem, MarkAuditLog, StudentMark, Parent,
    StudentParent,
)
from tests.bugfix.acad_helpers import (
    make_exam, make_exam_type, make_grade, make_mark, make_section, make_student, make_subject, make_year,
)

pytestmark = pytest.mark.django_db


def _class(org, n=2):
    section = make_section(org)
    students = [make_student(org, section, roll=str(i + 1)) for i in range(n)]
    return section, students


# ------------------------------------------------------------------ exams
def test_EXM_F01_create_exam(org_a, make_client):
    section, _ = _class(org_a)
    et, subj = make_exam_type(org_a), make_subject(org_a)
    r = make_client(org_a, 'school_staff').post('/academics/exams/', {
        'exam_type': str(et.id), 'academic_year': str(section.academic_year_id),
        'section': str(section.id), 'subject': str(subj.id), 'max_marks': '100'}, format='json')
    assert r.status_code == 201, r.data
    assert Exam.objects.filter(subject=subj).exists()


def test_EXM_create_with_foreign_references_rejected(org_a, org_b, make_client):
    section, _ = _class(org_a)
    r = make_client(org_a, 'school_admin').post('/academics/exams/', {
        'exam_type': str(make_exam_type(org_b).id), 'academic_year': str(section.academic_year_id),
        'section': str(section.id), 'subject': str(make_subject(org_a).id), 'max_marks': '100'}, format='json')
    assert r.status_code == 400


def test_EXM_students_and_parents_cannot_create_or_publish(org_a, make_client):
    section, _ = _class(org_a)
    exam = make_exam(org_a, section)
    body = {'exam_type': str(make_exam_type(org_a).id), 'academic_year': str(section.academic_year_id),
            'section': str(section.id), 'subject': str(make_subject(org_a).id), 'max_marks': '100'}
    for role in ('student', 'parent'):
        c = make_client(org_a, role)
        assert c.post('/academics/exams/', body, format='json').status_code == 403
        assert c.post(f'/academics/exams/{exam.id}/publish/').status_code == 403
        assert c.post('/academics/exams/bulk_publish/', {'section_id': str(section.id)}, format='json').status_code == 403
    assert make_client(org_a, 'school_staff').post(f'/academics/exams/{exam.id}/publish/').status_code == 200


def test_EXM_anonymous_denied(anon_client):
    assert anon_client.post('/academics/exams/bulk_publish/', {}, format='json').status_code in (401, 403)


def test_EXM_F18_cross_tenant_list(org_a, org_b, make_client):
    make_exam(org_b, make_section(org_b))
    assert make_client(org_a, 'school_staff', header_org=org_b).get('/academics/exams/').status_code == 403
    assert make_client(org_a, 'school_staff').get('/academics/exams/').data['count'] == 0


def test_EXM_F12_bulk_publish_cross_tenant(org_a, org_b, make_client):
    section_b = make_section(org_b)
    exam_b = make_exam(org_b, section_b)
    r = make_client(org_a, 'school_staff').post(
        '/academics/exams/bulk_publish/', {'section_id': str(section_b.id)}, format='json')
    assert r.status_code == 404
    exam_b.refresh_from_db()
    assert exam_b.is_published is False


def test_EXM_F11_bulk_publish_includes_grade_level_exams(org_a, make_client):
    section, _ = _class(org_a)
    year = section.academic_year
    year.is_current = True
    year.save()
    section_exam = make_exam(org_a, section)
    grade_exam = make_exam(org_a, None, grade=section.grade)
    r = make_client(org_a, 'school_staff').post(
        '/academics/exams/bulk_publish/', {'section_id': str(section.id)}, format='json')
    assert r.status_code == 200 and r.data['count'] == 2
    section_exam.refresh_from_db(), grade_exam.refresh_from_db()
    assert section_exam.is_published and grade_exam.is_published


def test_EXM_F05_F06_validation(org_a, make_client):
    section, _ = _class(org_a)
    other_grade = make_grade(org_a, section.academic_year, number=6)
    base = {'exam_type': str(make_exam_type(org_a).id), 'academic_year': str(section.academic_year_id),
            'subject': str(make_subject(org_a).id)}
    c = make_client(org_a, 'school_staff')
    assert c.post('/academics/exams/', {**base, 'grade': str(other_grade.id), 'section': str(section.id),
                                        'max_marks': '100'}, format='json').status_code == 400
    assert c.post('/academics/exams/', {**base, 'section': str(section.id), 'max_marks': '50',
                                        'passing_marks': '60'}, format='json').status_code == 400


# ------------------------------------------------------------------ marks
def test_MRK_F05_single_create(org_a, make_client):
    section, (s1, _) = _class(org_a)
    exam = make_exam(org_a, section)
    r = make_client(org_a, 'school_staff').post('/academics/student-marks/', {
        'exam': str(exam.id), 'student': str(s1.id), 'marks_obtained': '55', 'status': 'draft'}, format='json')
    assert r.status_code == 201, r.data
    assert StudentMark.objects.get(exam=exam, student=s1).grade


def test_MRK_create_with_foreign_student_rejected(org_a, org_b, make_client):
    section, _ = _class(org_a)
    exam = make_exam(org_a, section)
    foreign = make_student(org_b, make_section(org_b))
    r = make_client(org_a, 'school_staff').post('/academics/student-marks/', {
        'exam': str(exam.id), 'student': str(foreign.id), 'marks_obtained': '55'}, format='json')
    assert r.status_code == 400


def test_EXM_F14_locked_exam_rejects_bulk_and_patch(org_a, make_client):
    section, (s1, s2) = _class(org_a)
    exam = make_exam(org_a, section)
    mark = make_mark(exam, s1, 40, status='draft')
    exam.is_locked = True
    exam.save()
    c = make_client(org_a, 'school_staff')
    r = c.post('/academics/student-marks/bulk/', {'exam_id': str(exam.id), 'marks': [
        {'student_id': str(s1.id), 'marks_obtained': '90'}]}, format='json')
    assert r.status_code == 400 and 'locked' in str(r.data).lower()
    r = c.patch(f'/academics/student-marks/{mark.id}/', {'marks_obtained': '90'}, format='json')
    assert r.status_code == 400
    r = c.post('/academics/student-marks/', {'exam': str(exam.id), 'student': str(s2.id),
                                             'marks_obtained': '10'}, format='json')
    assert r.status_code == 400
    mark.refresh_from_db()
    assert mark.marks_obtained == Decimal('40')


def test_MRK_F11_published_exam_rejects_edits(org_a, make_client):
    section, (s1, _) = _class(org_a)
    exam = make_exam(org_a, section, is_published=True)
    mark = make_mark(exam, s1, 40)
    c = make_client(org_a, 'school_staff')
    assert c.post('/academics/student-marks/bulk/', {'exam_id': str(exam.id), 'marks': [
        {'student_id': str(s1.id), 'marks_obtained': '90'}]}, format='json').status_code == 400
    assert c.patch(f'/academics/student-marks/{mark.id}/', {'marks_obtained': '90'}, format='json').status_code == 400


def test_MRK_bulk_works_and_F10_audit_logged(org_a, make_client):
    section, (s1, s2) = _class(org_a)
    exam = make_exam(org_a, section)
    c = make_client(org_a, 'school_staff')
    first = c.post('/academics/student-marks/bulk/', {'exam_id': str(exam.id), 'marks': [
        {'student_id': str(s1.id), 'marks_obtained': '40'}, {'student_id': str(s2.id), 'is_absent': True}]},
        format='json')
    assert first.status_code == 201 and first.data['created'] == 2
    second = c.post('/academics/student-marks/bulk/', {'exam_id': str(exam.id), 'marks': [
        {'student_id': str(s1.id), 'marks_obtained': '70'}]}, format='json')
    assert second.data['updated'] == 1
    log = MarkAuditLog.objects.get()
    assert (log.old_marks, log.new_marks) == (Decimal('40'), Decimal('70'))


def test_MRK_bulk_foreign_exam_or_student_404(org_a, org_b, make_client):
    section_b, (sb, _) = _class(org_b)
    exam_b = make_exam(org_b, section_b)
    section, (s1, _) = _class(org_a)
    exam = make_exam(org_a, section)
    c = make_client(org_a, 'school_staff')
    assert c.post('/academics/student-marks/bulk/', {'exam_id': str(exam_b.id), 'marks': [
        {'student_id': str(s1.id), 'marks_obtained': '1'}]}, format='json').status_code == 404
    assert c.post('/academics/student-marks/bulk/', {'exam_id': str(exam.id), 'marks': [
        {'student_id': str(sb.id), 'marks_obtained': '1'}]}, format='json').status_code == 404
    assert not StudentMark.objects.filter(student=sb).exists()


def test_MRK_F12_by_exam_zero_marks_counted(org_a, make_client):
    section, (s1, s2) = _class(org_a)
    exam = make_exam(org_a, section)
    make_mark(exam, s1, 0)
    r = make_client(org_a, 'school_staff').get(f'/academics/student-marks/by-exam/?exam_id={exam.id}')
    assert r.status_code == 200
    row = next(x for x in r.data['students'] if x['student_id'] == str(s1.id))
    assert row['marks_obtained'] == 0.0
    assert r.data['stats']['marks_entered'] == 1 and r.data['stats']['pending'] == 1


def test_MRK_F13_by_exam_grade_level_exam(org_a, make_client):
    section, (s1, s2) = _class(org_a)
    exam = make_exam(org_a, None, grade=section.grade)
    r = make_client(org_a, 'school_staff').get(f'/academics/student-marks/by-exam/?exam_id={exam.id}')
    assert r.status_code == 200, r.content
    assert r.data['stats']['total_students'] == 2
    assert r.data['section_name'] == section.grade.name


def test_MRK_F19_analytics_cross_tenant(org_a, org_b, make_client):
    section_b, (sb, _) = _class(org_b)
    exam_b = make_exam(org_b, section_b)
    make_mark(exam_b, sb, 80)
    c = make_client(org_a, 'school_staff')
    r = c.get(f'/academics/student-marks/analytics/class-performance/?class_id={section_b.id}')
    assert r.status_code == 200 and r.data['total_students'] == 0
    r = c.get(f'/academics/student-marks/analytics/subject-comparison/?class_id={section_b.id}')
    assert r.data['subjects'] == []
    assert c.get(f'/academics/student-marks/analytics/student-progress/{sb.id}/').status_code == 404
    r = c.get(f'/academics/student-marks/analytics/grade-distribution/?exam_id={exam_b.id}')
    assert r.data['grades'] == []


def test_MRK_F22_audit_log_scoped_and_role_checked(org_a, org_b, make_client):
    sa, (a1, _) = _class(org_a)
    sb, (b1, _) = _class(org_b)
    for sec, st in ((sa, a1), (sb, b1)):
        m = make_mark(make_exam(sec.grade.academic_year.organization, sec), st, 10)
        MarkAuditLog.objects.create(student_mark=m, old_marks=1, new_marks=10)
    r = make_client(org_a, 'school_staff').get('/academics/mark-audit-logs/')
    assert r.status_code == 200 and r.data['count'] == 1
    assert make_client(org_a, 'school_staff', header_org=org_b).get('/academics/mark-audit-logs/').status_code == 403
    for role in ('student', 'parent'):
        assert make_client(org_a, role).get('/academics/mark-audit-logs/').status_code == 403


def test_MRK_U05_grade_scale_per_org_with_two_defaults(org_a, org_b):
    for org, letter in ((org_a, 'X'), (org_b, 'Y')):
        scale = GradingScale.all_objects.create(organization=org, name='s', is_default=True)
        GradeRange.objects.create(grading_scale=scale, grade=letter, min_percentage=0, max_percentage=100)
    section, (st, _) = _class(org_a)
    mark = make_mark(make_exam(org_a, section), st, 50)
    assert mark.grade == 'X'
    sb, (stb, _) = _class(org_b)
    assert make_mark(make_exam(org_b, sb), stb, 50).grade == 'Y'


# ------------------------------------------------------------------ results
def _marks_for(exam, students, values):
    for st, v in zip(students, values):
        make_mark(exam, st, v)


def test_RES_F01_calculate_and_rank(org_a, make_client):
    section, (s1, s2, s3) = _class(org_a, 3)
    et = make_exam_type(org_a)
    e1 = make_exam(org_a, section, exam_type=et, max_marks=100)
    e2 = make_exam(org_a, section, exam_type=et, max_marks=100)
    _marks_for(e1, (s1, s2, s3), (90, 70, 70))
    _marks_for(e2, (s1, s2, s3), (80, 60, 60))
    c = make_client(org_a, 'school_staff')
    r = c.post('/academics/exam-results/calculate/', {
        'section_id': str(section.id), 'exam_type_id': str(et.id),
        'academic_year_id': str(section.academic_year_id)}, format='json')
    assert r.status_code == 200, r.content
    ranks = {x.student_id: x.rank for x in ExamResult.objects.all()}
    assert ranks[s1.id] == 1 and ranks[s2.id] == 2 and ranks[s3.id] == 2
    top = ExamResult.objects.get(student=s1)
    assert top.total_marks_obtained == Decimal('170') and top.percentage == Decimal('85')
    assert top.grade == 'A'


def test_RES_F03_direct_create(org_a, make_client):
    section, (s1, _) = _class(org_a)
    et = make_exam_type(org_a)
    r = make_client(org_a, 'school_staff').post('/academics/exam-results/', {
        'student': str(s1.id), 'exam_type': str(et.id), 'academic_year': str(section.academic_year_id),
        'section': str(section.id)}, format='json')
    assert r.status_code == 201, r.content
    assert r.data['rank'] == 1


def test_RES_U02_grade_level_exam_counted_and_zero_vs_absent(org_a):
    section, (s1, s2) = _class(org_a)
    et = make_exam_type(org_a)
    grade_exam = make_exam(org_a, None, grade=section.grade, exam_type=et, max_marks=50)
    sec_exam = make_exam(org_a, section, exam_type=et, max_marks=50)
    make_mark(grade_exam, s1, 25)
    make_mark(sec_exam, s1, 0)                      # zero counts (obtained 0, max 50)
    make_mark(grade_exam, s2, None, is_absent=True)  # absent does not count
    make_mark(sec_exam, s2, 50)
    r1 = ExamResult.objects.create(student=s1, exam_type=et, academic_year=section.academic_year, section=section)
    r2 = ExamResult.objects.create(student=s2, exam_type=et, academic_year=section.academic_year, section=section)
    assert (r1.total_marks_obtained, r1.total_max_marks) == (Decimal('25'), Decimal('100'))
    assert (r2.total_marks_obtained, r2.total_max_marks) == (Decimal('50'), Decimal('50'))
    r1.refresh_from_db(), r2.refresh_from_db()
    assert (r2.rank, r1.rank) == (1, 2)


def test_RES_U05_all_bands_of_a_scale_stay_default(org_a):
    for letter, lo, hi in (('A+', 90, 100), ('A', 80, 90), ('B', 0, 80)):
        GradingSystem.all_objects.create(organization=org_a, name='CBSE', grade_name=letter,
                                         min_percentage=lo, max_percentage=hi, is_default=True)
    assert GradingSystem.all_objects.filter(organization=org_a, is_default=True).count() == 3
    section, (st, _) = _class(org_a)
    et = make_exam_type(org_a)
    make_mark(make_exam(org_a, section, exam_type=et), st, 95)
    res = ExamResult.objects.create(student=st, exam_type=et, academic_year=section.academic_year, section=section)
    assert res.grade == 'A+'


def test_RES_F09_cross_tenant(org_a, org_b, make_client):
    section_b, (sb, _) = _class(org_b)
    et_b = make_exam_type(org_b)
    result = ExamResult.objects.create(student=sb, exam_type=et_b, academic_year=section_b.academic_year,
                                       section=section_b)
    GradingSystem.all_objects.create(organization=org_b, name='n', grade_name='A', min_percentage=0, max_percentage=100)
    a = make_client(org_a, 'school_staff')
    assert a.get('/academics/exam-results/').data['count'] == 0
    assert a.get(f'/academics/exam-results/{result.id}/').status_code == 404
    assert a.get('/academics/grading-systems/').data['count'] == 0
    body = {'section_id': str(section_b.id), 'exam_type_id': str(et_b.id),
            'academic_year_id': str(section_b.academic_year_id)}
    assert a.post('/academics/exam-results/calculate/', body, format='json').status_code == 404
    a.post('/academics/exam-results/publish/', body, format='json')
    result.refresh_from_db()
    assert result.is_published is False
    assert make_client(org_a, 'school_staff', header_org=org_b).get('/academics/exam-results/').status_code == 403


def test_RES_F08_perms(org_a, anon_client, make_client):
    assert anon_client.get('/academics/exam-results/').status_code in (401, 403)
    for role in ('student', 'parent'):
        assert make_client(org_a, role).get('/academics/exam-results/').status_code == 403


def test_RES_grading_system_write_admin_only(org_a, make_client):
    body = {'name': 'n', 'grade_name': 'A', 'min_percentage': '0', 'max_percentage': '100'}
    assert make_client(org_a, 'school_staff').post('/academics/grading-systems/', body, format='json').status_code == 403
    r = make_client(org_a, 'school_admin').post('/academics/grading-systems/', body, format='json')
    assert r.status_code == 201
    assert GradingSystem.all_objects.get(id=r.data['id']).organization_id == org_a.id


# ------------------------------------------------------------------ report cards
def _published_card(org, with_grade_level=True):
    section, (s1, _) = _class(org)
    et = make_exam_type(org)
    sec_exam = make_exam(org, section, exam_type=et, max_marks=100, is_published=True)
    make_mark(sec_exam, s1, 60)
    if with_grade_level:
        ge = make_exam(org, None, grade=section.grade, exam_type=et, max_marks=100, is_published=True)
        make_mark(ge, s1, 80)
    return section, s1


def test_RPT_F06_report_card_includes_grade_level_exam(org_a, make_client):
    section, s1 = _published_card(org_a)
    r = make_client(org_a, 'school_staff').get(f'/academics/report-cards/{s1.id}/')
    assert r.status_code == 200, r.content
    assert r.data['totals']['obtained'] == 140.0 and r.data['totals']['max'] == 200.0


def test_RPT_F06_class_analytics_includes_grade_level_exam(org_a, make_client):
    section, s1 = _published_card(org_a)
    r = make_client(org_a, 'school_staff').get(f'/academics/analytics/class/{section.id}/')
    assert r.status_code == 200
    assert len(r.data['subject_wise_performance']) == 2


def test_RPT_F15_cross_tenant(org_a, org_b, make_client):
    section_b, sb = _published_card(org_b)
    a = make_client(org_a, 'school_staff')
    assert a.get(f'/academics/report-cards/{sb.id}/').status_code == 404
    assert a.get(f'/academics/analytics/student/{sb.id}/').status_code == 404
    assert a.get(f'/academics/analytics/class/{section_b.id}/').status_code == 404
    assert a.get(f'/academics/marks/my_child/{sb.id}/').status_code == 404
    assert make_client(org_a, 'school_staff', header_org=org_b).get(
        f'/academics/report-cards/{sb.id}/').status_code == 403


def test_RPT_F13_parent_can_read_own_childs_analytics_but_not_others(org_a, make_client):
    section, s1 = _published_card(org_a)
    other = make_student(org_a, section, roll='9')
    client = make_client(org_a, 'parent')
    parent = Parent.objects.create(
        user_profile=client.profile, first_name='P', last_name='Q', relation='father', email='p@x.com',
        phone='1', address_line1='x', city='x', state='x', postal_code='1', organization=org_a)
    StudentParent.objects.create(student=s1, parent=parent)
    assert client.get(f'/academics/analytics/student/{s1.id}/').status_code == 200
    assert client.get(f'/academics/analytics/student/{other.id}/').status_code == 403
    assert client.get(f'/academics/analytics/class/{section.id}/').status_code == 403
    # a student account must not read someone else's trends
    assert make_client(org_a, 'student').get(f'/academics/analytics/student/{s1.id}/').status_code == 403
