import pytest
from datetime import date

from accounts.models import UserProfile
from academics.models import Student, StudentEnrollment
from .acad_people_helpers import *  # noqa

URL = '/academics/students/'


def payload(section, **kw):
    d = dict(first_name='New', last_name='Kid', date_of_birth='2015-02-02', gender='female',
             admission_number='NEW001', admission_date='2025-06-10', current_section=str(section.id),
             address_line1='a', city='c', state='s', postal_code='123')
    d.update(kw)
    return d


def test_create_student_works_and_is_visible(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    r = c.post(URL, payload(sec), format='json')
    assert r.status_code == 201, r.content
    st = Student.all_objects.get(admission_number='NEW001')
    assert st.organization_id == org_a.id
    assert st.user_profile.organization_id == org_a.id
    assert Student.all_objects.filter(user_profile=st.user_profile).count() == 1
    r = c.get(URL)
    assert r.status_code == 200
    ids = [x['id'] for x in (r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data)]
    assert str(st.id) in ids


def test_create_student_with_other_school_section_rejected(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    other = make_section(org_b)
    r = c.post(URL, payload(other), format='json')
    assert r.status_code == 400
    assert not Student.all_objects.filter(admission_number='NEW001').exists()


def test_update_student_other_school_section_rejected(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    st = make_student(org_a)
    other = make_section(org_b)
    r = c.patch(f'{URL}{st.id}/', {'current_section': str(other.id)}, format='json')
    assert r.status_code == 400


def test_student_list_is_school_scoped(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    a = make_student(org_a)
    b = make_student(org_b)
    r = c.get(URL)
    data = r.data['results'] if 'results' in r.data else r.data
    ids = {x['id'] for x in data}
    assert str(a.id) in ids and str(b.id) not in ids
    assert c.get(f'{URL}{b.id}/').status_code == 404


def test_student_and_parent_cannot_list_students(org_a, make_client):
    for role in ('student', 'parent'):
        assert make_client(org_a, role).get(URL).status_code == 403
