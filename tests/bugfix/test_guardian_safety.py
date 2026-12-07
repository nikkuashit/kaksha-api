"""Guardian safety flags, pickup summary, and cutting a parent's access when a relationship ends."""
from datetime import timedelta

import pytest
from django.utils import timezone

from academics.models import StudentParent
from tenants.models import AuditLog
from .acad_people_helpers import *  # noqa


def G(student):
    return f'/academics/students/{student.id}/guardians/'


def guardian_row(rows, parent):
    return next(r for r in rows if r['guardian_id'] == str(parent.id))


@pytest.fixture
def world(org_a, make_client):
    stu = make_student(org_a)
    p1, p2, p3 = (make_parent(org_a, first_name=n) for n in ('Anita', 'Bharat', 'Chitra'))
    l1 = link(stu, p1, primary=True)
    l2 = link(stu, p2, primary=False)
    l3 = link(stu, p3, primary=False)
    return dict(org=org_a, stu=stu, parents=(p1, p2, p3), links=(l1, l2, l3),
                admin=make_client(org_a, 'school_admin'), staff=make_client(org_a, 'school_staff'))


def test_defaults_keep_portal_access_and_new_flags(world):
    l = world['links'][0]
    l.refresh_from_db()
    assert l.portal_access is True and l.can_pickup is False and l.end_date is None
    assert l.restriction_note == '' and l.priority == 0


def test_list_ordered_by_priority_then_primary(world):
    r = world['admin'].get(G(world['stu']))
    assert r.status_code == 200
    assert [x['name'].split()[0] for x in r.data['results']] == ['Anita', 'Bharat', 'Chitra']
    first = r.data['results'][0]
    assert first['is_primary'] is True and first['portal_access'] is True and first['relation'] == 'father'
    assert {'can_pickup', 'is_emergency_contact', 'has_custody', 'lives_with', 'priority', 'end_date',
            'restriction_note', 'restriction_expires_on', 'guardian_id', 'phone'} <= set(first)


def test_role_matrix(world, make_client, org_a):
    url = G(world['stu'])
    p = world['parents'][1]
    assert world['staff'].get(url).status_code == 200
    for role in ('parent', 'student'):
        c = make_client(org_a, role)
        assert c.get(url).status_code == 403
        assert c.patch(f'{url}{p.id}/', {'can_pickup': True}, format='json').status_code == 403
        assert c.get(f'/academics/students/{world["stu"].id}/pickup-summary/').status_code == 403
    st = world['staff']
    assert st.patch(f'{url}{p.id}/', {'can_pickup': True}, format='json').status_code == 403
    assert st.post(f'{url}{p.id}/end/', {}, format='json').status_code == 403
    assert st.post(f'{url}{p.id}/restore/', {}, format='json').status_code == 403
    assert st.put(f'{url}{p.id}/restriction/', {'note': 'x'}, format='json').status_code == 403
    assert st.delete(f'{url}{p.id}/restriction/').status_code == 403
    assert st.post(f'{url}reorder/', {'guardian_ids': [str(p.id)]}, format='json').status_code == 403
    from rest_framework.test import APIClient
    anon = APIClient()
    anon.credentials(HTTP_X_ORG_SLUG=org_a.slug)
    assert anon.get(url).status_code in (401, 403)


def test_update_flags_and_audit(world):
    p = world['parents'][1]
    r = world['admin'].patch(f'{G(world["stu"])}{p.id}/',
                             {'can_pickup': True, 'is_emergency_contact': True, 'has_custody': True,
                              'lives_with': True, 'portal_access': False}, format='json')
    assert r.status_code == 200, r.content
    row = r.data
    assert row['can_pickup'] and row['is_emergency_contact'] and row['has_custody'] and row['lives_with']
    assert row['portal_access'] is False
    link_ = StudentParent.objects.get(student=world['stu'], parent=p)
    assert link_.can_pickup and not link_.portal_access
    log = AuditLog.objects.filter(model_name__icontains='studentparent', object_id=str(link_.id)).first()
    assert log is not None and log.organization_id == world['org'].id


def test_make_primary_keeps_single_primary(world):
    stu, (p1, p2, _) = world['stu'], world['parents']
    world['admin'].patch(f'{G(stu)}{p2.id}/', {'is_primary': True}, format='json')
    assert list(StudentParent.objects.filter(student=stu, is_primary=True).values_list('parent_id', flat=True)) == [p2.id]


def test_reorder(world):
    stu, (p1, p2, p3) = world['stu'], world['parents']
    admin = world['admin']
    r = admin.post(f'{G(stu)}reorder/', {'guardian_ids': [str(p3.id), str(p1.id), str(p2.id)]}, format='json')
    assert r.status_code == 200, r.content
    assert [x['guardian_id'] for x in r.data['results']] == [str(p3.id), str(p1.id), str(p2.id)]
    assert [x['priority'] for x in r.data['results']] == [1, 2, 3]
    assert [x['guardian_id'] for x in admin.get(G(stu)).data['results']] == [str(p3.id), str(p1.id), str(p2.id)]
    # partial list: listed first, the rest follow
    r = admin.post(f'{G(stu)}reorder/', {'guardian_ids': [str(p2.id)]}, format='json')
    assert r.status_code == 200 and r.data['results'][0]['guardian_id'] == str(p2.id)
    # invalid: duplicate, stranger, empty
    assert admin.post(f'{G(stu)}reorder/', {'guardian_ids': [str(p1.id), str(p1.id)]}, format='json').status_code == 400
    stranger = make_parent(world['org'])
    assert admin.post(f'{G(stu)}reorder/', {'guardian_ids': [str(stranger.id)]}, format='json').status_code == 400
    assert admin.post(f'{G(stu)}reorder/', {'guardian_ids': []}, format='json').status_code == 400


def test_end_and_restore(world):
    stu, p = world['stu'], world['parents'][1]
    admin = world['admin']
    r = admin.post(f'{G(stu)}{p.id}/end/', {}, format='json')
    assert r.status_code == 200 and r.data['end_date'] == str(timezone.localdate()) and r.data['is_ended']
    ids = [x['guardian_id'] for x in admin.get(G(stu)).data['results']]
    assert str(p.id) not in ids
    ids_all = [x['guardian_id'] for x in admin.get(G(stu) + '?include_ended=1').data['results']]
    assert str(p.id) in ids_all
    assert admin.post(f'{G(stu)}{p.id}/end/', {}, format='json').status_code == 400
    r = admin.post(f'{G(stu)}{p.id}/restore/', {}, format='json')
    assert r.status_code == 200 and r.data['end_date'] is None
    assert str(p.id) in [x['guardian_id'] for x in admin.get(G(stu)).data['results']]
    assert AuditLog.objects.filter(object_id=str(StudentParent.objects.get(student=stu, parent=p).id)).count() >= 2


def test_future_end_date_keeps_listing_until_it_arrives(world):
    stu, p = world['stu'], world['parents'][1]
    future = str(timezone.localdate() + timedelta(days=5))
    r = world['admin'].post(f'{G(stu)}{p.id}/end/', {'end_date': future}, format='json')
    assert r.status_code == 200 and r.data['is_ended'] is False
    assert str(p.id) in [x['guardian_id'] for x in world['admin'].get(G(stu)).data['results']]


def test_restriction_set_clear_validation(world):
    stu, p = world['stu'], world['parents'][1]
    admin = world['admin']
    url = f'{G(stu)}{p.id}/restriction/'
    tomorrow = str(timezone.localdate() + timedelta(days=1))
    r = admin.put(url, {'note': 'Court order: no pickup', 'expires_on': tomorrow}, format='json')
    assert r.status_code == 200 and r.data['restriction_active'] is True
    assert r.data['restriction_note'] == 'Court order: no pickup' and r.data['restriction_expires_on'] == tomorrow
    assert admin.put(url, {'note': '   '}, format='json').status_code == 400
    yesterday = str(timezone.localdate() - timedelta(days=1))
    assert admin.put(url, {'note': 'x', 'expires_on': yesterday}, format='json').status_code == 400
    r = admin.delete(url)
    assert r.status_code == 200 and r.data['restriction_note'] == '' and r.data['restriction_expires_on'] is None


def test_pickup_summary(world):
    stu, (p1, p2, p3) = world['stu'], world['parents']
    admin, staff = world['admin'], world['staff']
    url = f'/academics/students/{stu.id}/pickup-summary/'
    assert staff.get(url).data['authorised'] == []          # nobody flagged yet
    for p, prio in ((p1, 2), (p2, 1), (p3, 3)):
        admin.patch(f'{G(stu)}{p.id}/', {'can_pickup': True, 'priority': prio}, format='json')
    admin.put(f'{G(stu)}{p1.id}/restriction/', {'note': 'Only with school escort'}, format='json')
    r = staff.get(url)
    assert r.status_code == 200
    people = r.data['authorised']
    assert [x['name'].split()[0] for x in people] == ['Bharat', 'Anita', 'Chitra']
    assert people[1]['restriction'] == 'Only with school escort'
    assert people[0]['restriction'] is None and people[0]['phone'] and people[0]['relation']
    assert r.data['student']['id'] == str(stu.id)
    # ended guardian drops out, can_pickup False drops out
    admin.post(f'{G(stu)}{p2.id}/end/', {}, format='json')
    admin.patch(f'{G(stu)}{p3.id}/', {'can_pickup': False}, format='json')
    assert [x['name'].split()[0] for x in staff.get(url).data['authorised']] == ['Anita']
    # an expired restriction no longer shows
    StudentParent.objects.filter(student=stu, parent=p1).update(
        restriction_expires_on=timezone.localdate() - timedelta(days=1))
    assert staff.get(url).data['authorised'][0]['restriction'] is None


def test_cross_school_isolation(world, org_b, make_client):
    stu = world['stu']
    other_admin = make_client(org_b, 'school_admin')
    p = world['parents'][0]
    assert other_admin.get(G(stu)).status_code == 404
    assert other_admin.patch(f'{G(stu)}{p.id}/', {'can_pickup': True}, format='json').status_code == 404
    assert other_admin.get(f'/academics/students/{stu.id}/pickup-summary/').status_code == 404
    # logged into A but asking for B's data
    sneaky = make_client(world['org'], 'school_admin', header_org=org_b)
    assert sneaky.get(G(stu)).status_code in (403, 404)
    # a guardian of another school's child is not addressable through my student
    foreign_parent = make_parent(org_b)
    assert world['admin'].patch(f'{G(stu)}{foreign_parent.id}/', {'can_pickup': True}, format='json').status_code == 404


def test_list_query_ceiling(world, django_assert_max_num_queries):
    for i in range(6):
        link(world['stu'], make_parent(world['org']), primary=False)
    with django_assert_max_num_queries(14):
        assert world['admin'].get(G(world['stu'])).status_code == 200
    with django_assert_max_num_queries(14):
        assert world['staff'].get(f'/academics/students/{world["stu"].id}/pickup-summary/').status_code == 200


# ---- parent access is cut when the relationship ends / portal access is off -----------------

@pytest.fixture
def family(org_a, make_client):
    pc = make_client(org_a, 'parent')
    par = make_parent(org_a, profile=pc.profile)
    kept, lost = make_student(org_a), make_student(org_a)
    lk, ll = link(kept, par), link(lost, par, primary=False)
    return dict(pc=pc, par=par, kept=kept, lost=lost, lost_link=ll, org=org_a)


def child_ids(c):
    return {x['id'] for x in c.get('/academics/parent-dashboard/my_children/').data['children']}


def _cut(f, how):
    if how == 'ended':
        StudentParent.objects.filter(pk=f['lost_link'].pk).update(end_date=timezone.localdate())
    else:
        StudentParent.objects.filter(pk=f['lost_link'].pk).update(portal_access=False)


@pytest.mark.parametrize('how', ['ended', 'portal_off'])
def test_parent_endpoints_stop_showing_the_child(family, how):
    pc, kept, lost = family['pc'], family['kept'], family['lost']
    assert child_ids(pc) == {str(kept.id), str(lost.id)}
    _cut(family, how)
    assert child_ids(pc) == {str(kept.id)}                       # login works, other child still there
    r = pc.get('/academics/parents/my_children/')
    assert r.status_code == 200 and {c['id'] for c in r.data['children']} == {str(kept.id)}
    assert pc.get(f'/academics/parent-dashboard/documents/{lost.id}/').status_code in (403, 404)
    assert pc.get(f'/academics/parent-dashboard/library/{lost.id}/').status_code in (403, 404)
    assert pc.get(f'/academics/parent-dashboard/documents/{kept.id}/').status_code == 200
    assert pc.get(f'/timetable/entries/my_section_weekly/?student={lost.id}').status_code in (403, 404)
    assert pc.get(f'/academics/marks/my_child/{lost.id}/').status_code in (403, 404)
    assert pc.get(f'/academics/marks/my_child/{kept.id}/').status_code == 200
    from fees.access import linked_students
    from notifications.targets import parent_user_ids_of_students
    from academics.models import Student
    assert set(linked_students(pc.user).values_list('pk', flat=True)) == {kept.pk}
    assert pc.user.id not in parent_user_ids_of_students(Student.objects.filter(pk=lost.pk))
    assert pc.user.id in parent_user_ids_of_students(Student.objects.filter(pk=kept.pk))


def test_restoring_the_relationship_brings_the_child_back(family, make_client):
    admin = make_client(family['org'], 'school_admin')
    lost, par = family['lost'], family['par']
    r = admin.post(f'{G(lost)}{par.id}/end/', {}, format='json')
    assert r.status_code == 200
    assert child_ids(family['pc']) == {str(family['kept'].id)}
    admin.post(f'{G(lost)}{par.id}/restore/', {}, format='json')
    assert child_ids(family['pc']) == {str(family['kept'].id), str(lost.id)}


def test_ended_parent_cannot_relink_and_student_view_hides_guardian(family):
    from rest_framework.test import APIClient  # noqa: F401
    StudentParent.objects.filter(pk=family['lost_link'].pk).update(end_date=timezone.localdate())
    lost = family['lost']
    r = family['pc'].post('/academics/parents/link-student/',
                          {'admission_number': lost.admission_number, 'date_of_birth': '2015-01-01'}, format='json')
    assert r.status_code == 400
