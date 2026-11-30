"""Academic years, grades, sections, settings, allocation (API-ACAD-YR/GRD/SEC/SET/ALLOC)."""
from datetime import date

import pytest

from academics.models import (
    AcademicYear, Grade, GradeType, Section, SchoolSettings, StudentEnrollment, Exam,
)
from tests.bugfix.acad_helpers import (
    make_exam_type, make_grade, make_layout, make_section, make_student, make_subject, make_year,
)

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------- academic years
def test_YR_F08_cross_tenant_read_blocked(org_a, org_b, make_client):
    make_year(org_b, 'B-year')
    c = make_client(org_a, 'school_admin', header_org=org_b)
    assert c.get('/academics/academic-years/').status_code == 403


def test_YR_list_only_own_school(org_a, org_b, make_client):
    make_year(org_a, 'A-year')
    make_year(org_b, 'B-year')
    r = make_client(org_a, 'school_staff').get('/academics/academic-years/')
    assert [y['name'] for y in r.data['results']] == ['A-year']


def test_YR_F03_students_and_parents_cannot_write(org_a, make_client):
    body = {'name': '2030-31', 'start_date': '2030-06-01', 'end_date': '2031-05-31'}
    for role in ('student', 'parent'):
        assert make_client(org_a, role).post('/academics/academic-years/', body, format='json').status_code == 403
    assert make_client(org_a, 'school_admin').post('/academics/academic-years/', body, format='json').status_code == 201


def test_YR_F09_duplicate_name_same_org_is_400_but_ok_in_other_org(org_a, org_b, make_client):
    body = {'name': '2030-31', 'start_date': '2030-06-01', 'end_date': '2031-05-31'}
    a = make_client(org_a, 'school_admin')
    assert a.post('/academics/academic-years/', body, format='json').status_code == 201
    assert a.post('/academics/academic-years/', body, format='json').status_code == 400
    assert make_client(org_b, 'school_admin').post('/academics/academic-years/', body, format='json').status_code == 201


def test_YR_F10_start_must_precede_end(org_a, make_client):
    body = {'name': 'bad', 'start_date': '2031-06-01', 'end_date': '2030-05-31'}
    assert make_client(org_a, 'school_admin').post('/academics/academic-years/', body, format='json').status_code == 400


def test_YR_F11_current_creates_one_year_in_the_org(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    first = c.get('/academics/academic-years/current/')
    second = c.get('/academics/academic-years/current/')
    assert first.status_code == 200 and second.status_code == 200
    assert first.data['id'] == second.data['id']
    years = AcademicYear.all_objects.filter(organization=org_a)
    assert years.count() == 1
    assert c.get('/academics/academic-years/').data['count'] == 1


def test_YR_U03_current_flag_only_clears_own_school(org_a, org_b):
    a1 = make_year(org_a, 'A1', current=True)
    b1 = make_year(org_b, 'B1', current=True)
    a2 = make_year(org_a, 'A2', current=True)  # no request context at all
    a1.refresh_from_db(), b1.refresh_from_db()
    assert a1.is_current is False
    assert b1.is_current is True
    assert a2.is_current is True


def test_YR_F06_set_current_is_per_school_and_admin_only(org_a, org_b, make_client):
    a1 = make_year(org_a, 'A1', current=True)
    a2 = make_year(org_a, 'A2')
    b1 = make_year(org_b, 'B1', current=True)
    assert make_client(org_a, 'student').post(f'/academics/academic-years/{a2.id}/set-current/').status_code == 403
    assert make_client(org_a, 'school_staff').post(f'/academics/academic-years/{a2.id}/set-current/').status_code == 403
    assert make_client(org_a, 'school_admin').post(f'/academics/academic-years/{a2.id}/set-current/').status_code == 200
    for y in (a1, a2, b1):
        y.refresh_from_db()
    assert (a1.is_current, a2.is_current, b1.is_current) == (False, True, True)


# ---------------------------------------------------------------- grade types / grades
def test_GRD_F04_initialize_defaults_belongs_to_org(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    r = c.post('/academics/grade-types/initialize_defaults/')
    assert r.status_code == 200
    again = c.post('/academics/grade-types/initialize_defaults/')
    assert again.data['created'] == 0
    assert GradeType.all_objects.filter(organization=org_a).count() == r.data['created'] > 0
    assert GradeType.all_objects.filter(organization__isnull=True).count() == 0
    assert c.get('/academics/grade-types/').data['count'] == r.data['created']
    assert make_client(org_b, 'school_admin').get('/academics/grade-types/').data['count'] == 0


def test_GRD_F04_initialize_defaults_admin_only(org_a, make_client):
    assert make_client(org_a, 'school_staff').post('/academics/grade-types/initialize_defaults/').status_code == 403


def test_GRD_F07_create_grade(org_a, make_client):
    year = make_year(org_a)
    GradeType.all_objects.create(organization=org_a, number=7, name='Class 7', short_name='7',
                                 category='middle', display_order=7)
    subject = make_subject(org_a)
    c = make_client(org_a, 'school_admin')
    r = c.post('/academics/grades/', {'number': 7, 'name': 'Class 7', 'academic_year': str(year.id),
                                       'subject_ids': [str(subject.id)]}, format='json')
    assert r.status_code == 201, r.data
    assert Grade.objects.get(id=r.data['id']).subjects.count() == 1


def test_GRD_create_grade_with_other_schools_year_or_subject_rejected(org_a, org_b, make_client):
    GradeType.all_objects.create(organization=org_a, number=7, name='Class 7', short_name='7',
                                 category='middle', display_order=7)
    c = make_client(org_a, 'school_admin')
    foreign_year = make_year(org_b)
    r = c.post('/academics/grades/', {'number': 7, 'name': 'Class 7', 'academic_year': str(foreign_year.id)},
               format='json')
    assert r.status_code == 400
    own_year = make_year(org_a)
    r = c.post('/academics/grades/', {'number': 7, 'name': 'Class 7', 'academic_year': str(own_year.id),
                                      'subject_ids': [str(make_subject(org_b).id)]}, format='json')
    assert r.status_code == 400


def test_GRD_F12_cross_tenant_blocked(org_a, org_b, make_client):
    make_grade(org_b)
    c = make_client(org_a, 'school_admin', header_org=org_b)
    assert c.get('/academics/grades/').status_code == 403
    own = make_client(org_a, 'school_admin')
    assert own.get('/academics/grades/').data['count'] == 0


def test_GRD_write_permissions(org_a, make_client):
    year = make_year(org_a)
    for role in ('student', 'parent', 'school_staff'):
        assert make_client(org_a, role).post(
            '/academics/grades/', {'number': 5, 'name': 'x', 'academic_year': str(year.id)}, format='json'
        ).status_code == 403


# ---------------------------------------------------------------- sections
def test_SEC_F01_create_section(org_a, make_client):
    grade = make_grade(org_a)
    r = make_client(org_a, 'school_admin').post(
        '/academics/sections/', {'grade': str(grade.id), 'name': 'A', 'academic_year': str(grade.academic_year_id)},
        format='json')
    assert r.status_code == 201, r.data


def test_SEC_create_with_other_schools_grade_rejected(org_a, org_b, make_client):
    grade = make_grade(org_b)
    r = make_client(org_a, 'school_admin').post(
        '/academics/sections/', {'grade': str(grade.id), 'name': 'A', 'academic_year': str(grade.academic_year_id)},
        format='json')
    assert r.status_code in (400, 404)
    assert not Section.objects.filter(grade=grade).exists()


def test_SEC_F09_cross_tenant_blocked(org_a, org_b, make_client):
    make_section(org_b)
    assert make_client(org_a, 'school_admin', header_org=org_b).get('/academics/sections/').status_code == 403
    assert make_client(org_a, 'school_admin').get('/academics/sections/').data['count'] == 0


def test_SEC_F14_assign_class_teacher_cross_tenant(org_a, org_b, make_client):
    section = make_section(org_a)
    own_teacher = make_client(org_a, 'school_staff')
    foreign_teacher = make_client(org_b, 'school_staff')
    admin = make_client(org_a, 'school_admin')
    url = f'/academics/sections/{section.id}/assign-class-teacher/'
    assert admin.post(url, {'class_teacher_id': str(foreign_teacher.profile.id)}, format='json').status_code == 404
    section.refresh_from_db()
    assert section.class_teacher is None
    assert admin.post(url, {'class_teacher_id': str(own_teacher.profile.id)}, format='json').status_code == 200
    section.refresh_from_db()
    assert section.class_teacher_id == own_teacher.profile.id


def test_SEC_assign_class_teacher_and_overrides_admin_only(org_a, make_client):
    section = make_section(org_a)
    subject = make_subject(org_a)
    teacher = make_client(org_a, 'school_staff')
    for role in ('student', 'parent', 'school_staff'):
        c = make_client(org_a, role)
        assert c.post(f'/academics/sections/{section.id}/assign-class-teacher/',
                      {'class_teacher_id': str(teacher.profile.id)}, format='json').status_code == 403
        assert c.post(f'/academics/sections/{section.id}/subject-overrides/',
                      {'subject_id': str(subject.id), 'override_type': 'add'}, format='json').status_code == 403
    admin = make_client(org_a, 'school_admin')
    assert admin.post(f'/academics/sections/{section.id}/subject-overrides/',
                      {'subject_id': str(subject.id), 'override_type': 'add'}, format='json').status_code == 201


def test_SEC_subject_override_with_foreign_subject_is_404(org_a, org_b, make_client):
    section = make_section(org_a)
    r = make_client(org_a, 'school_admin').post(
        f'/academics/sections/{section.id}/subject-overrides/',
        {'subject_id': str(make_subject(org_b).id), 'override_type': 'add'}, format='json')
    assert r.status_code == 404


# ---------------------------------------------------------------- settings
def test_SET_S01_get_settings(org_a, make_client):
    r = make_client(org_a, 'school_staff').get('/academics/school-settings/')
    assert r.status_code == 200, r.content
    assert r.data['admission_number_prefix'] == 'SVP'
    assert SchoolSettings.all_objects.filter(organization=org_a).count() == 1


def test_SET_F01_patch_as_admin_and_F02_non_admin_403(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    r = admin.patch('/academics/school-settings/anything/', {'admission_number_prefix': 'abc'}, format='json')
    assert r.status_code == 200, r.content
    assert r.data['admission_number_prefix'] == 'ABC'
    for role in ('student', 'parent', 'school_staff'):
        assert make_client(org_a, role).patch(
            '/academics/school-settings/anything/', {'admission_number_prefix': 'XYZ'}, format='json'
        ).status_code == 403


def test_SET_F03_prefix_validation(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    assert admin.patch('/academics/school-settings/x/', {'admission_number_prefix': 'AB1'}, format='json').status_code == 400


def test_SET_F05_cross_tenant_blocked(org_a, org_b, make_client):
    assert make_client(org_a, 'school_admin', header_org=org_b).get('/academics/school-settings/').status_code == 403


def test_SET_patch_foreign_academic_year_rejected(org_a, org_b, make_client):
    foreign = make_year(org_b)
    r = make_client(org_a, 'school_admin').patch(
        '/academics/school-settings/x/', {'current_academic_year': str(foreign.id)}, format='json')
    assert r.status_code == 400


# ---------------------------------------------------------------- allocation
def _pool(org, n=2):
    grade = make_grade(org)
    section = make_section(org, grade)
    enrollments = []
    for i in range(n):
        st = make_student(org, None, roll=str(i))
        enrollments.append(StudentEnrollment.objects.create(
            student=st, grade=grade, section=None, academic_year=grade.academic_year,
            roll_number=str(i), is_current=True, enrolled_date=date(2025, 6, 1)))
    return grade, section, enrollments


def test_ALLOC_F11_student_and_parent_cannot_commit_preview_pool(org_a, make_client):
    grade, section, enr = _pool(org_a)
    body = {'assignments': [{'enrollment_id': str(enr[0].id), 'section_id': str(section.id)}]}
    for role in ('student', 'parent'):
        c = make_client(org_a, role)
        assert c.post(f'/academics/grades/{grade.id}/allocation-commit/', body, format='json').status_code == 403
        assert c.post(f'/academics/grades/{grade.id}/allocation-preview/', {}, format='json').status_code == 403
        assert c.get(f'/academics/grades/{grade.id}/pool-students/').status_code == 403
    enr[0].refresh_from_db()
    assert enr[0].section_id is None


def test_ALLOC_F13_cross_tenant(org_a, org_b, make_client):
    grade, section, enr = _pool(org_b)
    body = {'assignments': [{'enrollment_id': str(enr[0].id), 'section_id': str(section.id)}]}
    admin_a = make_client(org_a, 'school_admin')
    assert admin_a.post(f'/academics/grades/{grade.id}/allocation-commit/', body, format='json').status_code == 404
    assert admin_a.get(f'/academics/grades/{grade.id}/pool-students/').status_code == 404
    assert make_client(org_a, 'school_admin', header_org=org_b).post(
        f'/academics/grades/{grade.id}/allocation-commit/', body, format='json').status_code == 403


def test_ALLOC_F07_malformed_item_is_400(org_a, make_client):
    grade, section, enr = _pool(org_a)
    admin = make_client(org_a, 'school_admin')
    for bad in ([{'section_id': str(section.id)}], [{'enrollment_id': str(enr[0].id)}], ['x'], [{}]):
        assert admin.post(f'/academics/grades/{grade.id}/allocation-commit/', {'assignments': bad},
                          format='json').status_code == 400


def test_ALLOC_commit_works_and_F08_capacity_enforced(org_a, make_client):
    grade, _, enr = _pool(org_a, n=3)
    layout, desks = make_layout(org_a, rows=1, columns=1)  # one desk, capacity 2
    section = make_section(org_a, grade, name='B', layout=layout)
    admin = make_client(org_a, 'school_admin')
    too_many = [{'enrollment_id': str(e.id), 'section_id': str(section.id)} for e in enr]
    assert admin.post(f'/academics/grades/{grade.id}/allocation-commit/', {'assignments': too_many},
                      format='json').status_code == 400
    ok = too_many[:2]
    r = admin.post(f'/academics/grades/{grade.id}/allocation-commit/', {'assignments': ok}, format='json')
    assert r.status_code == 200 and r.data['updated'] == 2


def test_EXM_F21_create_exams_forbidden_for_student_parent_and_teacher(org_a, make_client):
    grade = make_grade(org_a)
    et = make_exam_type(org_a)
    for role in ('student', 'parent', 'school_staff'):
        r = make_client(org_a, role).post(f'/academics/grades/{grade.id}/create-exams/',
                                          {'exam_type_id': str(et.id)}, format='json')
        assert r.status_code == 403
    assert not Exam.objects.filter(grade=grade).exists()
    subject = make_subject(org_a)
    grade.subjects.add(subject)
    r = make_client(org_a, 'school_admin').post(f'/academics/grades/{grade.id}/create-exams/',
                                                {'exam_type_id': str(et.id)}, format='json')
    assert r.status_code == 201 and r.data['created'] == 1


def test_EXM_create_exams_cross_tenant_exam_type_404(org_a, org_b, make_client):
    grade = make_grade(org_a)
    r = make_client(org_a, 'school_admin').post(
        f'/academics/grades/{grade.id}/create-exams/', {'exam_type_id': str(make_exam_type(org_b).id)},
        format='json')
    assert r.status_code == 404
