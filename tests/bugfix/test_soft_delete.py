"""Soft delete: students, parents, staff and marks are never removed through the API."""
import pytest
from django.utils import timezone

from academics.models import Parent, Student, StudentMark, StudentParent
from hr.models import EmployeeProfile
from id_cards.models import IDCard
from tenants.models import AuditLog
from . import acad_helpers as ah
from .acad_people_helpers import *  # noqa
from .money_helpers import make_fee
from .ops_a_helpers import make_employee

S = '/academics/students/'


def ids(r):
    data = r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data
    return {str(x['id']) for x in data}


@pytest.fixture
def world(org_a, make_client):
    section = make_section(org_a)
    stu = make_student(org_a, section)
    keep = make_student(org_a, section)
    return dict(org=org_a, section=section, stu=stu, keep=keep,
                admin=make_client(org_a, 'school_admin'), staff=make_client(org_a, 'school_staff'))


# ------------------------------------------------------------------ students

def test_student_delete_is_soft_and_hidden_everywhere(world):
    admin, stu, keep = world['admin'], world['stu'], world['keep']
    assert stu.id in {x.id for x in Student.objects.all()}
    r = admin.delete(f'{S}{stu.id}/')
    assert r.status_code == 204
    row = Student.all_objects.get(pk=stu.pk)                      # still in the database
    assert row.deleted_at is not None and row.deleted_by_id == admin.user.id and row.status == 'active'
    assert Student.objects.filter(pk=stu.pk).count() == 0
    assert ids(admin.get(S)) == {str(keep.id)}
    assert admin.get(f'{S}{stu.id}/').status_code == 404
    assert ids(admin.get(S + f'?search={stu.last_name}')) == set()
    assert ids(admin.get(S + f'?current_section={world["section"].id}')) == {str(keep.id)}
    assert ids(admin.get(S + f'by_section/?section_id={world["section"].id}')) == {str(keep.id)}
    assert ids(world['staff'].get(S)) == {str(keep.id)}
    assert admin.patch(f'{S}{stu.id}/', {'first_name': 'Z'}, format='json').status_code == 404
    assert AuditLog.objects.filter(action='delete', object_id=str(stu.id)).exists()
    assert admin.delete(f'{S}{stu.id}/').status_code == 404       # already gone


def test_include_deleted_and_only_deleted_for_admin(world):
    admin, staff, stu, keep = world['admin'], world['staff'], world['stu'], world['keep']
    admin.delete(f'{S}{stu.id}/')
    assert ids(admin.get(S + '?include_deleted=1')) == {str(stu.id), str(keep.id)}
    assert ids(admin.get(S + '?only_deleted=1')) == {str(stu.id)}
    deleted = next(x for x in admin.get(S + '?only_deleted=1').data['results'] if x['id'] == str(stu.id))
    assert deleted['deleted_at']
    assert ids(staff.get(S + '?include_deleted=1')) == {str(keep.id)}      # ignored for non-admins
    assert ids(staff.get(S + '?only_deleted=1')) == {str(keep.id)}


def test_student_delete_restore_roles(world, make_client, org_b):
    stu = world['stu']
    org = world['org']
    for role in ('school_staff', 'parent', 'student'):
        assert make_client(org, role).delete(f'{S}{stu.id}/').status_code == 403
    assert Student.objects.filter(pk=stu.pk).exists()
    world['admin'].delete(f'{S}{stu.id}/')
    for role in ('school_staff', 'parent', 'student'):
        assert make_client(org, role).post(f'{S}{stu.id}/restore/').status_code in (403, 404)
    other = make_client(org_b, 'school_admin')
    assert other.post(f'{S}{stu.id}/restore/').status_code == 404
    assert other.delete(f'{S}{stu.id}/').status_code == 404
    assert Student.all_objects.get(pk=stu.pk).deleted_at is not None


def test_student_restore(world):
    admin, stu = world['admin'], world['stu']
    admin.delete(f'{S}{stu.id}/')
    r = admin.post(f'{S}{stu.id}/restore/')
    assert r.status_code == 200 and r.data['deleted_at'] is None
    row = Student.objects.get(pk=stu.pk)
    assert row.deleted_at is None and row.deleted_by_id is None
    assert admin.get(f'{S}{stu.id}/').status_code == 200
    assert AuditLog.objects.filter(action='restore', object_id=str(stu.id)).exists()


def test_cross_school_student_delete_isolation(world, org_b, make_client):
    foreign = make_student(org_b)
    assert world['admin'].delete(f'{S}{foreign.id}/').status_code == 404
    assert Student.all_objects.get(pk=foreign.pk).deleted_at is None
    assert ids(make_client(org_b, 'school_admin').get(S + '?include_deleted=1')) == {str(foreign.id)}


def test_history_is_preserved(world):
    stu, org = world['stu'], world['org']
    fee = make_fee(org, student=stu)
    exam = ah.make_exam(org, section=world['section'])
    mark = ah.make_mark(exam, stu, 80)
    world['admin'].delete(f'{S}{stu.id}/')
    fee.refresh_from_db()
    assert fee.student_id == stu.id and fee.student.deleted_at is not None      # relation still resolves
    assert fee.student.full_name
    assert StudentMark.all_objects.filter(pk=mark.pk, deleted_at__isnull=True).exists()
    from fees.models import StudentFee
    assert StudentFee.objects.filter(pk=fee.pk).exists()


def test_deleted_student_id_card_is_revoked(world):
    stu = world['stu']
    stu_card = IDCard.all_objects.filter(student=stu).first()
    assert stu_card is not None and stu_card.status in IDCard.ACTIVE_STATUSES
    world['admin'].delete(f'{S}{stu.id}/')
    stu_card.refresh_from_db()
    assert stu_card.status not in IDCard.ACTIVE_STATUSES
    keep_card = IDCard.all_objects.filter(student=world['keep']).first()
    assert keep_card is None or keep_card.status in IDCard.ACTIVE_STATUSES


def test_parent_loses_access_to_deleted_child_but_not_others(world, make_client):
    org = world['org']
    pc = make_client(org, 'parent')
    par = make_parent(org, profile=pc.profile)
    link(world['stu'], par)
    link(world['keep'], par, primary=False)

    def kids(url, key='children'):
        return {c['id'] for c in pc.get(url).data[key]}

    assert kids('/academics/parent-dashboard/my_children/') == {str(world['stu'].id), str(world['keep'].id)}
    world['admin'].delete(f'{S}{world["stu"].id}/')
    assert kids('/academics/parent-dashboard/my_children/') == {str(world['keep'].id)}
    assert kids('/academics/parents/my_children/') == {str(world['keep'].id)}
    assert pc.get(f'/academics/parent-dashboard/documents/{world["stu"].id}/').status_code in (403, 404)
    assert pc.get(f'/timetable/entries/my_section_weekly/?student={world["stu"].id}').status_code in (403, 404)
    assert pc.get(f'/academics/marks/my_child/{world["stu"].id}/').status_code in (403, 404)
    from fees.access import linked_students
    assert set(linked_students(pc.user).values_list('pk', flat=True)) == {world['keep'].pk}
    # restoring brings the child back
    world['admin'].post(f'{S}{world["stu"].id}/restore/')
    assert len(kids('/academics/parent-dashboard/my_children/')) == 2


def test_student_list_query_ceiling(world, django_assert_max_num_queries):
    # The list serializer looks photos up per row (2 queries/student, pre-existing); everything else is
    # constant, so the ceiling is 2 per student plus a fixed overhead.
    for _ in range(25):
        make_student(world['org'], world['section'])
    ceiling = 2 * 27 + 12
    with django_assert_max_num_queries(ceiling):
        assert world['admin'].get(S).status_code == 200
    with django_assert_max_num_queries(ceiling):
        assert world['admin'].get(S + '?only_deleted=1').status_code == 200


# ------------------------------------------------------------------ parents

def test_parent_soft_delete_restore_and_access(world, make_client):
    org = world['org']
    pc = make_client(org, 'parent')
    par = make_parent(org, profile=pc.profile)
    link(world['stu'], par)
    P = '/academics/parents/'
    assert pc.get('/academics/parent-dashboard/my_children/').data['children']
    assert make_client(org, 'school_staff').delete(f'{P}{par.id}/').status_code == 403
    assert world['admin'].delete(f'{P}{par.id}/').status_code == 204
    assert Parent.all_objects.get(pk=par.pk).deleted_at is not None
    assert StudentParent.objects.filter(parent=par).exists()                 # link rows kept
    assert world['admin'].get(f'{P}{par.id}/').status_code == 404
    assert str(par.id) not in ids(world['admin'].get(P))
    assert str(par.id) in ids(world['admin'].get(P + '?include_deleted=1'))
    assert str(par.id) in ids(world['admin'].get(P + '?only_deleted=1'))
    assert pc.get('/academics/parent-dashboard/my_children/').data['children'] == []
    assert pc.get('/academics/parents/my_children/').data['children'] == []
    assert world['admin'].get(f'/academics/students/{world["stu"].id}/guardians/').data['count'] == 0
    assert world['admin'].post(f'{P}{par.id}/restore/').status_code == 200
    assert len(pc.get('/academics/parent-dashboard/my_children/').data['children']) == 1


# ------------------------------------------------------------------ marks

def test_mark_soft_delete_restore_and_reentry(world, make_client):
    org, stu = world['org'], world['stu']
    exam = ah.make_exam(org, section=world['section'])
    mark = ah.make_mark(exam, stu, 70)
    M = '/academics/student-marks/'
    assert world['admin'].delete(f'{M}{mark.id}/').status_code == 204
    row = StudentMark.all_objects.get(pk=mark.pk)
    assert row.deleted_at is not None and float(row.marks_obtained) == 70.0
    assert StudentMark.objects.filter(pk=mark.pk).count() == 0
    assert world['admin'].get(f'{M}{mark.id}/').status_code == 404
    assert str(mark.id) not in ids(world['admin'].get(M))
    assert str(mark.id) in ids(world['admin'].get(M + '?only_deleted=1'))
    assert str(mark.id) not in ids(world['staff'].get(M + '?include_deleted=1'))
    assert world['staff'].post(f'{M}{mark.id}/restore/').status_code in (403, 404)
    assert world['admin'].post(f'{M}{mark.id}/restore/').status_code == 200
    assert StudentMark.objects.filter(pk=mark.pk).exists()
    # re-entering marks for a deleted mark revives it instead of a duplicate-key 500
    world['admin'].delete(f'{M}{mark.id}/')
    r = world['admin'].post(M, {'exam': str(exam.id), 'student': str(stu.id), 'marks_obtained': '55',
                                'status': 'draft'}, format='json')
    assert r.status_code == 201, r.content
    assert StudentMark.all_objects.filter(exam=exam, student=stu).count() == 1
    world['admin'].delete(f'{M}{mark.id}/')
    r = world['admin'].post(M + 'bulk/', {'exam_id': str(exam.id), 'marks': [
        {'student_id': str(stu.id), 'marks_obtained': '60'}]}, format='json')
    assert r.status_code == 201, r.content
    assert StudentMark.all_objects.filter(exam=exam, student=stu).count() == 1
    assert float(StudentMark.objects.get(exam=exam, student=stu).marks_obtained) == 60.0


def test_mark_isolation(world, org_b, make_client):
    foreign_exam = ah.make_exam(org_b, section=make_section(org_b))
    fmark = ah.make_mark(foreign_exam, make_student(org_b), 50)
    assert world['admin'].delete(f'/academics/student-marks/{fmark.id}/').status_code == 404
    assert StudentMark.objects.filter(pk=fmark.pk).exists()


# ------------------------------------------------------------------ staff

def test_staff_soft_delete_restore(world, make_client, org_b):
    org = world['org']
    emp = make_employee(org)
    E = '/hr/employees/'
    assert world['admin'].get(f'{E}{emp.id}/').status_code == 200
    assert make_client(org, 'school_staff').delete(f'{E}{emp.id}/').status_code == 403
    assert world['admin'].delete(f'{E}{emp.id}/').status_code == 204
    row = EmployeeProfile.all_objects.get(pk=emp.pk)
    assert row.deleted_at is not None and row.deleted_by_id == world['admin'].user.id
    assert row.employment_status == 'active'
    assert world['admin'].get(f'{E}{emp.id}/').status_code == 404
    assert str(emp.id) not in ids(world['admin'].get(E))
    assert str(emp.id) in ids(world['admin'].get(E + '?include_deleted=1'))
    assert ids(world['admin'].get(E + '?only_deleted=1')) == {str(emp.id)}
    assert make_client(org_b, 'school_admin').post(f'{E}{emp.id}/restore/').status_code == 404
    assert make_client(org, 'school_staff').post(f'{E}{emp.id}/restore/').status_code == 403
    assert world['admin'].post(f'{E}{emp.id}/restore/').status_code == 200
    assert world['admin'].get(f'{E}{emp.id}/').status_code == 200
