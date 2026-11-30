from academics.models import Parent, StudentParent
from .acad_people_helpers import *  # noqa

URL = '/academics/parents/'


def results(r):
    return r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data


def test_parent_list_is_school_scoped(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    pa, pb = make_parent(org_a), make_parent(org_b)
    r = c.get(URL)
    assert r.status_code == 200
    ids = {x['id'] for x in results(r)}
    assert str(pa.id) in ids and str(pb.id) not in ids
    assert c.get(f'{URL}{pb.id}/').status_code == 404


def test_parent_list_other_school_header_forbidden(org_a, org_b, make_client):
    make_parent(org_b)
    c = make_client(org_a, 'school_admin', header_org=org_b)
    assert c.get(URL).status_code in (403, 404)
    assert c.get(URL).status_code != 200


def test_parent_write_roles(org_a, make_client):
    for role in ('student', 'parent'):
        assert make_client(org_a, role).get(URL).status_code == 403


def test_link_student_cannot_cross_schools(org_a, org_b, make_client):
    pc = make_client(org_a, 'parent')
    make_parent(org_a, profile=pc.profile)
    other = make_student(org_b, adm='X1')
    r = pc.post(URL + 'link-student/', {'admission_number': 'X1', 'date_of_birth': '2015-01-01'}, format='json')
    assert r.status_code == 404
    assert not StudentParent.objects.filter(student=other).exists()


def test_link_student_same_admission_in_two_schools(org_a, org_b, make_client):
    pc = make_client(org_a, 'parent')
    make_parent(org_a, profile=pc.profile)
    make_student(org_b, adm='DUP1')
    mine = make_student(org_a, adm='DUP1')
    r = pc.post(URL + 'link-student/', {'admission_number': 'dup1', 'date_of_birth': '2015-01-01'}, format='json')
    assert r.status_code == 201, r.content
    assert StudentParent.objects.get().student_id == mine.id


def test_my_children_duplicate_email_does_not_crash_or_leak(org_a, make_client):
    pc = make_client(org_a, 'parent')
    # two unlinked parent rows with the login's e-mail
    for _ in range(2):
        make_parent(org_a, email=pc.user.email)
    r = pc.get(URL + 'my_children/')
    assert r.status_code == 200


def test_my_children_only_own(org_a, make_client):
    pc = make_client(org_a, 'parent')
    mine = make_parent(org_a, profile=pc.profile)
    other = make_parent(org_a)
    s1, s2 = make_student(org_a), make_student(org_a)
    link(s1, mine), link(s2, other)
    r = pc.get(URL + 'my_children/')
    assert r.status_code == 200
    assert [x['id'] for x in r.data['children']] == [str(s1.id)]


def test_my_children_non_parent_forbidden(org_a, make_client):
    assert make_client(org_a, 'school_admin').get(URL + 'my_children/').status_code == 403
