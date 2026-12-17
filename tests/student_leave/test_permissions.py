"""Who may do what, per role."""
import pytest

from tests.student_leave.conftest import URL, body

pytestmark = pytest.mark.django_db
OTHER_ROLES = ['student', 'driver', 'accountant', 'clerk', 'nurse', 'counsellor']


def test_anonymous_is_refused(anon_client, school):
    assert anon_client.get(URL).status_code in (401, 403)


@pytest.mark.parametrize('role', OTHER_ROLES)
def test_other_roles_get_403_everywhere(role, school, make_client):
    c = make_client(school.org, role)
    req = school.leave()
    assert c.get(URL).status_code == 403
    assert c.get(f'{URL}{req.pk}/').status_code == 403
    assert c.post(URL, body(school.student), format='json').status_code == 403
    assert c.post(f'{URL}{req.pk}/approve/', {}, format='json').status_code == 403
    assert c.get(f'{URL}pending-count/').status_code == 403
    assert c.get('/student-leave/parent/children-summary/').status_code == 403


def test_parent_can_create_list_cancel_but_not_decide(school):
    g = school.guardian()
    r = g.client.post(URL, body(school.student), format='json')
    assert r.status_code == 201, r.content
    rid = r.json()['id']
    assert g.client.get(URL).json()['count'] == 1
    assert g.client.post(f'{URL}{rid}/approve/', {}, format='json').status_code == 403
    assert g.client.post(f'{URL}{rid}/reject/', {}, format='json').status_code == 403
    assert g.client.get(f'{URL}pending-count/').status_code == 403
    assert g.client.delete(f'{URL}{rid}/').status_code == 403
    assert g.client.patch(f'{URL}{rid}/', {'status': 'cancelled'}, format='json').status_code == 200


def test_teacher_cannot_create_or_cancel_or_delete(school):
    req = school.leave()
    assert school.teacher.post(URL, body(school.student), format='json').status_code == 403
    assert school.teacher.patch(f'{URL}{req.pk}/', {'status': 'cancelled'}, format='json').status_code == 403
    assert school.teacher.delete(f'{URL}{req.pk}/').status_code == 403
    assert school.teacher.get(f'{URL}{req.pk}/').status_code == 200


def test_admin_can_do_everything_in_the_school(school):
    g = school.guardian()
    req = school.leave(by=g.client.user)
    assert school.admin.get(URL).json()['count'] == 1
    assert school.admin.post(f'{URL}{req.pk}/approve/', {'note': 'ok'}, format='json').status_code == 200
    assert school.admin.get(f'{URL}pending-count/').json() == {'count': 0}
    r = school.admin.post(URL, body(school.student, frm=5), format='json')
    assert r.status_code == 201
    assert school.admin.patch(f"{URL}{r.json()['id']}/", {'status': 'cancelled'}, format='json').status_code == 403


def test_super_admin_needs_a_school(school, make_client):
    sa = make_client(school.org, 'super_admin', header_org=school.org)
    assert sa.get(URL).status_code == 200


def test_group_viewer_is_read_only(school, g1_setup):
    viewer = g1_setup
    req = school.leave()
    assert viewer.get(URL).status_code == 200
    assert viewer.post(f'{URL}{req.pk}/approve/', {}, format='json').status_code == 403
    assert viewer.post(URL, body(school.student), format='json').status_code == 403
    assert viewer.delete(f'{URL}{req.pk}/').status_code == 403


def test_group_owner_acting_in_the_school_can_decide(school, group_owner):
    req = school.leave()
    assert group_owner.post(f'{URL}{req.pk}/approve/', {}, format='json').status_code == 200


def test_children_summary_is_parent_only(school):
    assert school.teacher.get('/student-leave/parent/children-summary/').status_code == 403
    assert school.admin.get('/student-leave/parent/children-summary/').status_code == 403
