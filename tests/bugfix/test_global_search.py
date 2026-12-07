"""GET /search/: role matrix, masking, isolation, ranking, limits, query ceiling."""
import itertools
from datetime import date

import pytest

from academics.models import Student
from .acad_people_helpers import link, make_parent, make_section, make_student as _make_student, make_year
from .ops_a_helpers import make_department, make_designation, make_employee

URL = '/search/'
pytestmark = pytest.mark.django_db
_n = itertools.count(1)


def make_student(org, section=None, adm=None, first_name=None, last_name=None, **kw):
    s = _make_student(org, section, adm=adm, **kw)
    if first_name or last_name:
        Student.all_objects.filter(pk=s.pk).update(first_name=first_name or s.first_name,
                                                   last_name=last_name or s.last_name)
        s.refresh_from_db()
    return s


def search(c, q, **params):
    return c.get(URL, {'q': q, **params})


def titles(resp, type_=None):
    return [r['title'] for r in resp.data['results'] if type_ in (None, r['type'])]


@pytest.fixture
def world(org_a, org_b, make_client):
    sec = make_section(org_a, number=5, name='A')
    aarav = make_student(org_a, sec, adm='SVP25001', first_name='Aarav', last_name='Sharma')
    aaravi = make_student(org_a, sec, adm='SVP25002', first_name='Zed', last_name='Aaravson')
    inactive = make_student(org_a, sec, adm='SVP24009', first_name='Aaron', last_name='Gone')
    Student.all_objects.filter(pk=inactive.pk).update(status='dropped')
    inactive.refresh_from_db()
    other = make_student(org_b, make_section(org_b), adm='SVP25001', first_name='Aarav', last_name='Other')
    parent_client = make_client(org_a, 'parent')
    par = make_parent(org_a, parent_client.profile, first_name='Ramesh', last_name='Sharma',
                      phone='9876543210', email='ramesh@fam.com')
    link(aarav, par)
    stranger_parent = make_parent(org_a, None, first_name='Rakesh', last_name='Stranger', phone='9123456780')
    link(aaravi, stranger_parent)
    make_parent(org_b, None, first_name='Ramesh', last_name='Other', phone='9876543210')
    dept, desig = make_department(org_a, name='Science'), make_designation(org_a, name='Teacher')
    emp = make_employee(org_a, department=dept, designation=desig, code='EMP77',
                        user=None)
    emp.user.first_name, emp.user.last_name = 'Meera', 'Iyer'
    emp.user.save()
    make_employee(org_b, code='EMP77').user.__class__.objects.filter(
        pk=make_employee(org_b, code='EMP78').user_id).update(first_name='Meera')
    return dict(aarav=aarav, aaravi=aaravi, inactive=inactive, other=other, parent_client=parent_client,
                par=par, emp=emp)


def test_requires_auth(anon_client):
    assert search(anon_client, 'aa').status_code in (401, 403)


def test_admin_sees_students_parents_staff(world, org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    r = search(admin, 'Aarav')
    assert r.status_code == 200
    names = titles(r, 'student')
    assert names[0] == 'Aarav Sharma'            # prefix beats contains
    assert 'Zed Aaravson' in names               # contains
    assert 'Aaron Gone' not in names
    assert 'Aarav Other' not in names            # other school
    assert set(r.data['results'][0]) == {'type', 'id', 'title', 'subtitle', 'badge', 'url', 'active'}
    assert titles(search(admin, 'Ramesh'), 'parent') == ['Ramesh Sharma']
    staff = search(admin, 'EMP77', types='staff').data['results']
    assert [s['title'] for s in staff] == ['Meera Iyer']
    assert 'Science' in staff[0]['subtitle'] and 'EMP77' in staff[0]['subtitle']
    assert titles(search(admin, 'science', types='staff')) == ['Meera Iyer']


def test_student_match_fields(world, org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    assert titles(search(admin, 'svp25001')) == ['Aarav Sharma']                      # admission number, case-insens
    assert 'Aarav Sharma' in titles(search(admin, world['aarav'].roll_number, types='students'))
    assert 'Aarav Sharma' in titles(search(admin, 'aarav sha'))                       # full name
    assert 'Aarav Sharma' in titles(search(admin, 'Grade 5'))                         # class
    assert 'Aarav Sharma' in titles(search(admin, '98765'))                           # parent phone
    assert 'Aarav Sharma' in titles(search(admin, 'ramesh@fam'))                      # parent email (admin)


def test_exact_admission_number_ranks_first(org_a, make_client):
    sec = make_section(org_a)
    make_student(org_a, sec, adm='AB12', first_name='Ab12x', last_name='Z')
    make_student(org_a, sec, adm='XAB12', first_name='A', last_name='B')
    make_student(org_a, sec, adm='AB12X', first_name='C', last_name='D')
    admin = make_client(org_a, 'school_admin')
    assert search(admin, 'ab12').data['results'][0]['subtitle'].startswith('Adm. AB12 ')


def test_exact_phone_ranks_first(org_a, make_client):
    sec = make_section(org_a)
    s1 = make_student(org_a, sec, first_name='Pq', last_name='One')
    s2 = make_student(org_a, sec, first_name='Pq', last_name='Two')
    link(s1, make_parent(org_a, phone='9000000001'))
    link(s2, make_parent(org_a, phone='9000000011'))
    r = search(make_client(org_a, 'school_admin'), '9000000011', types='students')
    assert titles(r) == ['Pq Two']  # 9000000001 is not a substring of ...011? exact beats contains anyway


def test_min_length_and_limit(org_a, make_client):
    sec = make_section(org_a)
    for i in range(12):
        make_student(org_a, sec, first_name='Kiran', last_name=f'L{i:02d}')
    admin = make_client(org_a, 'school_admin')
    r = search(admin, 'k')
    assert r.data['results'] == [] and 'detail' in r.data
    assert len(search(admin, 'Kiran').data['results']) == 8
    assert len(search(admin, 'Kiran', limit=3).data['results']) == 3
    assert len(search(admin, 'Kiran', limit=500).data['results']) == 8
    assert len(search(admin, 'Kiran', limit='abc').data['results']) == 8


def test_inactive_handling(world, org_a, make_client):
    admin, staff, parent = (make_client(org_a, 'school_admin'), make_client(org_a, 'school_staff'),
                            world['parent_client'])
    assert 'Aaron Gone' not in titles(search(admin, 'Aaron'))
    r = search(admin, 'Aaron', include_inactive=1)
    hit = [x for x in r.data['results'] if x['title'] == 'Aaron Gone'][0]
    assert hit['active'] is False
    assert 'Aaron Gone' in titles(search(staff, 'Aaron', include_inactive=1))
    assert 'Aaron Gone' not in titles(search(parent, 'Aaron', include_inactive=1))


def test_deleted_at_filter_only_when_field_exists(world, org_a, make_client):
    # no deleted_at yet on these models -> must not crash; if it exists, deleted rows vanish
    admin = make_client(org_a, 'school_admin')
    assert search(admin, 'Aarav').status_code == 200
    if any(f.name == 'deleted_at' for f in Student._meta.get_fields()):
        from django.utils import timezone
        Student.all_objects.filter(pk=world['aarav'].pk).update(deleted_at=timezone.now())
        assert 'Aarav Sharma' not in titles(search(admin, 'Aarav'))


def test_school_staff_sees_masked_phone_and_limited_staff(world, org_a, make_client):
    staff = make_client(org_a, 'school_staff')
    assert 'Aarav Sharma' in titles(search(staff, 'Aarav'))
    p = search(staff, 'Ramesh', types='parents').data['results'][0]
    assert '9876543210' not in p['subtitle'] and p['subtitle'].endswith('******3210')
    assert 'ramesh@fam.com' not in str(p)
    assert 'Aarav Sharma' not in titles(search(staff, 'ramesh@fam'))     # email is not a staff search key
    e = search(staff, 'Meera', types='staff').data['results']
    assert [x['title'] for x in e] == ['Meera Iyer']
    assert e[0]['subtitle'] == 'Teacher' and 'EMP77' not in str(e[0]) and 'Science' not in str(e[0])
    assert search(staff, 'EMP77', types='staff').data['results'] == []   # code not searchable by staff


def test_parent_sees_only_own_children(world, org_a, make_client):
    parent = world['parent_client']
    r = search(parent, 'Aarav')
    assert titles(r) == ['Aarav Sharma']
    assert all(x['type'] == 'student' for x in r.data['results'])
    assert r.data['results'][0]['url'] == f"/parent/child/{world['aarav'].id}"
    assert search(parent, 'Aaravson').data['results'] == []             # someone else's child
    assert search(parent, 'Ramesh', types='parents,staff').data['results'] == []
    assert search(parent, 'Meera', types='staff').data['results'] == []


@pytest.mark.parametrize('role', ['student', 'driver'])
def test_student_and_driver_get_no_people(world, org_a, make_client, role):
    r = search(make_client(org_a, role), 'Aarav')
    assert r.status_code == 200 and r.data['results'] == []


def test_isolation_between_schools(world, org_a, org_b, make_client):
    admin_b = make_client(org_b, 'school_admin')
    names = titles(search(admin_b, 'Aarav'))
    assert names == ['Aarav Other']
    assert 'Ramesh Sharma' not in titles(search(admin_b, 'Ramesh'))
    # logged into A but asking for B's data
    spoof = make_client(org_a, 'school_admin', header_org=org_b)
    assert search(spoof, 'Aarav').status_code in (401, 403)


def test_accent_insensitive_query(org_a, make_client):
    make_student(org_a, make_section(org_a), first_name='Rene', last_name='Dupont')
    make_student(org_a, make_section(org_a), first_name='Zoë', last_name='Dupont')
    admin = make_client(org_a, 'school_admin')
    assert 'Zoë Dupont' in titles(search(admin, 'Zoë'))
    assert 'Rene Dupont' in titles(search(admin, 'René'))


def test_query_ceiling_with_1000_students(org_a, make_client, django_assert_max_num_queries):
    year = make_year(org_a)
    sec = make_section(org_a, year=year)
    from datetime import date as d
    Student.all_objects.bulk_create([
        Student(organization=org_a, current_section=sec, academic_year=year, admission_number=f'BULK{i:05d}',
                roll_number=str(i), first_name=f'Name{i}', last_name='Bulk', date_of_birth=d(2015, 1, 1),
                gender='male', address_line1='x', city='c', state='s', postal_code='1',
                admission_date=d(2020, 6, 1), status='active')
        for i in range(1000)
    ])
    admin = make_client(org_a, 'school_admin')
    # Auth/tenant middleware + DRF authentication cost a fixed 6 queries on EVERY request
    # (measured with a too-short query, which searches nothing). The search itself must add <= 4
    # (one per type plus one for parent subtitles), regardless of table size.
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    with CaptureQueriesContext(connection) as base:
        search(admin, 'N')
    with django_assert_max_num_queries(len(base) + 4):
        r = search(admin, 'Name99')
    assert r.status_code == 200 and len(r.data['results']) == 8
    assert r.data['results'][0]['title'].startswith('Name99')
