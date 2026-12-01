from datetime import date
from decimal import Decimal

from academics.models import Attendance, Exam, ExamType, StudentMark, Subject
from .acad_people_helpers import *  # noqa

D = '/academics/parent-dashboard/'


def setup_family(org, make_client):
    pc = make_client(org, 'parent')
    par = make_parent(org, profile=pc.profile)
    child = make_student(org)
    link(child, par)
    return pc, par, child


def mk_exam(org, student, published):
    et = ExamType.all_objects.create(organization=org, name=f'T{published}', code=f'T{int(published)}')
    sub = make_subject(org)
    exam = Exam.objects.create(
        name=f'Exam {published}', exam_type=et, subject=sub, section=student.current_section,
        academic_year=student.academic_year, exam_date=date(2026, 1, 10), max_marks=100, passing_marks=33,
        is_published=published)
    StudentMark.objects.create(exam=exam, student=student, marks_obtained=Decimal('80'), percentage=Decimal('80'),
                               grade='A', status='submitted')
    return exam


def test_my_children_only_own_children(org_a, make_client):
    pc, par, child = setup_family(org_a, make_client)
    other = make_student(org_a)
    link(other, make_parent(org_a))
    r = pc.get(D + 'my_children/')
    assert r.status_code == 200
    assert [c['id'] for c in r.data['children']] == [str(child.id)]


def test_non_parent_roles_forbidden(org_a, make_client):
    child = make_student(org_a)
    for role in ('school_admin', 'school_staff', 'student'):
        c = make_client(org_a, role)
        assert c.get(D + 'my_children/').status_code == 403
        assert c.get(f'{D}attendance/{child.id}/').status_code == 403
        assert c.get(f'{D}academics/{child.id}/').status_code == 403


def test_other_parents_child_forbidden(org_a, make_client):
    pc, par, child = setup_family(org_a, make_client)
    other = make_student(org_a)
    link(other, make_parent(org_a))
    for part in ('attendance', 'academics', 'fees', 'dashboard', 'library'):
        assert pc.get(f'{D}{part}/{other.id}/').status_code == 403
        assert pc.get(f'{D}{part}/{child.id}/').status_code == 200


def test_cross_school_child_forbidden(org_a, org_b, make_client):
    pc, par, child = setup_family(org_a, make_client)
    foreign = make_student(org_b)
    link(foreign, par)   # even a bogus link must not expose another school's child... via header
    r = pc.get(f'{D}attendance/{foreign.id}/')
    assert r.status_code in (403, 404)


def test_blank_email_does_not_match_other_parents(org_a, make_client):
    pc = make_client(org_a, 'parent')
    pc.user.email = ''
    pc.user.save()
    stranger = make_parent(org_a, email='')
    link(make_student(org_a), stranger)
    r = pc.get(D + 'my_children/')
    assert r.status_code == 200 and r.data['count'] == 0
    r = pc.get('/academics/parents/my_children/')
    assert r.status_code == 200 and r.data['children'] == []


def test_unpublished_marks_hidden(org_a, make_client):
    pc, par, child = setup_family(org_a, make_client)
    mk_exam(org_a, child, False)
    published = mk_exam(org_a, child, True)
    r = pc.get(f'{D}academics/{child.id}/')
    assert r.status_code == 200
    assert [e['exam_id'] for e in r.data['exam_results']] == [str(published.id)]
    r = pc.get(f'{D}dashboard/{child.id}/')
    assert r.status_code == 200
    assert len(r.data['academics']['recent_results']) <= 1


def test_attendance_summary_reads_own_child(org_a, make_client):
    pc, par, child = setup_family(org_a, make_client)
    Attendance.objects.create(student=child, section=child.current_section, academic_year=child.academic_year,
                              date=date(2026, 1, 5), status='absent')
    r = pc.get(f'{D}attendance/{child.id}/?academic_year={child.academic_year_id}')
    assert r.status_code == 200 and r.data['summary']['absent'] == 1


def test_a_mark_of_zero_is_shown_as_zero_not_blank(org_a, make_client):
    pc, par, child = setup_family(org_a, make_client)
    exam = mk_exam(org_a, child, True)
    StudentMark.objects.filter(exam=exam, student=child).update(
        marks_obtained=Decimal('0'), percentage=Decimal('0'), grade='F')
    r = pc.get(f'{D}academics/{child.id}/')
    assert r.status_code == 200
    entry = [e for e in r.data['exam_results'] if e['exam_id'] == str(exam.id)][0]
    assert entry['marks_obtained'] == 0.0
    r = pc.get(f'{D}dashboard/{child.id}/')
    assert r.status_code == 200
    assert r.data['academics']['recent_results'][0]['marks'] == 0.0
