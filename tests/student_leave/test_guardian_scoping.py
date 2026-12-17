"""A parent only ever touches their own (currently linked) children."""
from datetime import timedelta

import pytest
from django.utils import timezone

from tests.bugfix.acad_people_helpers import make_student
from tests.student_leave.conftest import URL, body

pytestmark = pytest.mark.django_db


def test_other_child_is_404_for_create_detail_cancel(school):
    g = school.guardian()
    other = make_student(school.org, school.section)
    foreign = school.leave(student=other)
    assert g.client.post(URL, body(other), format='json').status_code == 404
    assert g.client.get(f'{URL}{foreign.pk}/').status_code == 404
    assert g.client.patch(f'{URL}{foreign.pk}/', {'status': 'cancelled'}, format='json').status_code == 404
    assert g.client.get(URL).json()['count'] == 0
    assert g.client.get(f'{URL}?student={other.pk}').json()['count'] == 0


def test_list_shows_only_own_children_requests(school):
    g = school.guardian()
    other = make_student(school.org, school.section)
    mine = school.leave()
    school.leave(student=other)
    ids = [r['id'] for r in g.client.get(URL).json()['results']]
    assert ids == [str(mine.pk)]


def test_second_guardian_of_same_child_sees_it(school):
    g1, g2 = school.guardian(), school.guardian()
    r = g1.client.post(URL, body(school.student), format='json').json()
    assert [x['id'] for x in g2.client.get(URL).json()['results']] == [r['id']]


def test_ended_link_loses_access(school):
    g = school.guardian(end_date=timezone.localdate() - timedelta(days=1))
    req = school.leave()
    assert g.client.get(URL).json()['count'] == 0
    assert g.client.get(f'{URL}{req.pk}/').status_code == 404
    assert g.client.post(URL, body(school.student), format='json').status_code == 404


def test_link_ending_later_cuts_off_existing_history(school):
    g = school.guardian()
    req = school.leave()
    assert g.client.get(f'{URL}{req.pk}/').status_code == 200
    g.link.end_date = timezone.localdate()
    g.link.save()
    assert g.client.get(f'{URL}{req.pk}/').status_code == 404


def test_portal_access_off_loses_access(school):
    g = school.guardian(portal=False)
    req = school.leave()
    assert g.client.get(URL).json()['count'] == 0
    assert g.client.get(f'{URL}{req.pk}/').status_code == 404
    assert g.client.post(URL, body(school.student), format='json').status_code == 404


def test_other_tenant_is_invisible(school, school_b):
    g_b = school_b.guardian()
    req = school.leave()
    assert g_b.client.get(f'{URL}{req.pk}/').status_code == 404
    assert g_b.client.get(URL).json()['count'] == 0
    assert school_b.admin.get(f'{URL}{req.pk}/').status_code == 404
    assert school_b.admin.post(f'{URL}{req.pk}/approve/', {}, format='json').status_code == 404
    assert school_b.admin.post(URL, body(school.student), format='json').status_code == 404
    assert school_b.admin.get(URL).json()['count'] == 0
    assert school_b.teacher.get(f'{URL}pending-count/').json() == {'count': 0}


def test_header_for_another_school_is_refused(school, school_b, make_client):
    c = make_client(school.org, 'school_admin', header_org=school_b.org)
    assert c.get(URL).status_code in (403, 404)


def test_deleted_student_requests_disappear(school):
    g = school.guardian()
    school.leave()
    school.student.soft_delete()
    assert g.client.get(URL).json()['count'] == 0
    assert school.admin.get(URL).json()['count'] == 0


def test_inactive_child_cannot_get_new_leave(school):
    g = school.guardian()
    school.student.status = 'inactive'
    school.student.save()
    assert g.client.post(URL, body(school.student), format='json').status_code == 404


def test_parent_with_no_children_sees_nothing(school, make_client):
    lonely = make_client(school.org, 'parent')
    school.leave()
    assert lonely.get(URL).json()['count'] == 0
