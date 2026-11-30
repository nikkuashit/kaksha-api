from datetime import date

from academics.models import StudentEnrollment, Grade, Section
from .acad_people_helpers import *  # noqa

URL = '/academics/student-enrollments/'


def results(r):
    return r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data


def enroll(student, section=None, year=None, roll='1', current=True):
    section = section or student.current_section
    return StudentEnrollment.objects.create(
        student=student, grade=section.grade if section else None, section=section,
        academic_year=year or section.academic_year, roll_number=roll,
        enrolled_date=date(2025, 6, 1), is_current=current)


def test_list_works_and_is_school_scoped(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    mine, theirs = enroll(make_student(org_a)), enroll(make_student(org_b))
    r = c.get(URL)
    assert r.status_code == 200, r.content
    assert [x['id'] for x in results(r)] == [str(mine.id)]
    assert 'status' in results(r)[0]
    assert c.get(f'{URL}{theirs.id}/').status_code == 404
    assert c.get(f'{URL}?status=active&search=Stu&ordering=roll_number').status_code == 200


def test_create_enrollment(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    st = make_student(org_a)
    sec = st.current_section
    r = c.post(URL, {'student': str(st.id), 'section': str(sec.id), 'academic_year': str(sec.academic_year_id),
                     'roll_number': '7', 'enrolled_date': '2025-06-01', 'notes': 'hi'}, format='json')
    assert r.status_code == 201, r.content
    e = StudentEnrollment.objects.get()
    assert e.enrolled_by == c.profile and e.status == 'active' and e.notes == 'hi'
    # duplicate for same year is a 400, not a 500
    r = c.post(URL, {'student': str(st.id), 'section': str(sec.id), 'academic_year': str(sec.academic_year_id),
                     'roll_number': '7', 'enrolled_date': '2025-06-01'}, format='json')
    assert r.status_code == 400


def test_create_with_other_school_refs_rejected(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    st_b = make_student(org_b)
    sec_b = st_b.current_section
    r = c.post(URL, {'student': str(st_b.id), 'section': str(sec_b.id), 'academic_year': str(sec_b.academic_year_id),
                     'roll_number': '7', 'enrolled_date': '2025-06-01'}, format='json')
    assert r.status_code == 400
    assert StudentEnrollment.objects.count() == 0


def test_transfer_section(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    st = make_student(org_a)
    e = enroll(st)
    target = Section.objects.create(grade=st.current_section.grade, name='B', academic_year=st.academic_year)
    r = c.post(f'{URL}{e.id}/transfer-section/', {'target_section_id': str(target.id), 'reason': 'merge'}, format='json')
    assert r.status_code == 200, r.content
    e.refresh_from_db(); st.refresh_from_db()
    assert e.section_id == target.id and st.current_section_id == target.id
    assert StudentEnrollment.objects.filter(student=st).count() == 1
    assert 'merge' in e.notes


def test_transfer_section_rejections(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    st = make_student(org_a)
    e = enroll(st)
    other_grade = make_section(org_a, year=st.academic_year)
    r = c.post(f'{URL}{e.id}/transfer-section/', {'target_section_id': str(other_grade.id)}, format='json')
    assert r.status_code == 400
    foreign = make_section(org_b)
    assert c.post(f'{URL}{e.id}/transfer-section/', {'target_section_id': str(foreign.id)}, format='json').status_code == 404
    pool = enroll(make_student(org_a), section=None, year=st.academic_year)
    pool.section = None; pool.save()
    target = Section.objects.create(grade=st.current_section.grade, name='C', academic_year=st.academic_year)
    assert c.post(f'{URL}{pool.id}/transfer-section/', {'target_section_id': str(target.id)}, format='json').status_code == 400


def test_promote(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    st = make_student(org_a)
    e = enroll(st)
    year2 = make_year(org_a, current=False)
    sec2 = make_section(org_a, year=year2)
    r = c.post(f'{URL}{e.id}/promote/', {'target_section_id': str(sec2.id), 'target_academic_year_id': str(year2.id),
                                         'roll_number': 5}, format='json')
    assert r.status_code == 201, r.content
    e.refresh_from_db(); st.refresh_from_db()
    assert e.status == 'promoted' and not e.is_current
    assert st.current_section_id == sec2.id
    new = StudentEnrollment.objects.get(student=st, academic_year=year2)
    assert new.is_current and new.roll_number == '5' and new.enrolled_by == c.profile


def test_promote_same_year_is_400(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    st = make_student(org_a)
    e = enroll(st)
    sec2 = make_section(org_a, year=st.academic_year)
    r = c.post(f'{URL}{e.id}/promote/', {'target_section_id': str(sec2.id),
                                         'target_academic_year_id': str(st.academic_year_id)}, format='json')
    assert r.status_code == 400
    e.refresh_from_db()
    assert e.is_current and e.status == 'active'


def test_promote_other_school_404(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    e = enroll(make_student(org_a))
    sec_b = make_section(org_b)
    r = c.post(f'{URL}{e.id}/promote/', {'target_section_id': str(sec_b.id),
                                         'target_academic_year_id': str(sec_b.academic_year_id)}, format='json')
    assert r.status_code == 404


def test_withdraw(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    e = enroll(make_student(org_a))
    r = c.post(f'{URL}{e.id}/withdraw/', {'reason': 'moved'}, format='json')
    assert r.status_code == 200, r.content
    e.refresh_from_db()
    assert e.status == 'withdrawn' and e.exit_reason == 'dropped'


def test_roles(org_a, make_client):
    st = make_student(org_a)
    e = enroll(st)
    for role in ('student', 'parent', 'school_staff'):
        c = make_client(org_a, role)
        assert c.post(f'{URL}{e.id}/withdraw/', {}, format='json').status_code == 403
        assert c.post(URL, {}, format='json').status_code == 403
        assert c.patch(f'{URL}{e.id}/', {'roll_number': '9'}, format='json').status_code == 403


def test_student_and_parent_see_only_their_own(org_a, make_client):
    mine_st, other_st = make_student(org_a), make_student(org_a)
    mine, other = enroll(mine_st), enroll(other_st)
    sc = make_client(org_a, 'student')
    mine_st.user_profile = sc.profile; mine_st.save()
    assert [x['id'] for x in results(sc.get(URL))] == [str(mine.id)]
    pc = make_client(org_a, 'parent')
    par = make_parent(org_a, profile=pc.profile)
    link(other_st, par)
    assert [x['id'] for x in results(pc.get(URL))] == [str(other.id)]
