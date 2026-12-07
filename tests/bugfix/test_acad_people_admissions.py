from academics.models import Student, Parent, StudentParent, SchoolSettings
from accounts.models import UserProfile
from .acad_people_helpers import *  # noqa

URL = '/academics/admissions/'


def body(section, **kw):
    d = dict(first_name='Adm', last_name='Kid', date_of_birth='2015-03-03', gender='male',
             current_section=str(section.id),
             parents=[dict(first_name='Pa', last_name='Rent', relation='father', phone='9111111111', email='pa@x.com')])
    d.update(kw)
    return d


def test_admission_sets_organization_everywhere(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    r = c.post(URL, body(sec), format='json')
    assert r.status_code == 201, r.content
    st = Student.all_objects.get(id=r.data['id'])
    assert st.organization_id == org_a.id
    assert st.user_profile.organization_id == org_a.id
    par = Parent.all_objects.get()
    assert par.organization_id == org_a.id and par.user_profile.organization_id == org_a.id


def test_sibling_reuses_parent_by_phone(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    assert c.post(URL, body(sec), format='json').status_code == 201
    assert c.post(URL, body(sec, first_name='Sib'), format='json').status_code == 201
    assert Parent.all_objects.count() == 1
    assert StudentParent.objects.count() == 2


def test_same_phone_in_other_school_is_a_separate_parent(org_a, org_b, make_client):
    ca, cb = make_client(org_a, 'school_admin'), make_client(org_b, 'school_admin')
    assert ca.post(URL, body(make_section(org_a)), format='json').status_code == 201
    assert cb.post(URL, body(make_section(org_b)), format='json').status_code == 201
    assert Parent.all_objects.filter(organization=org_a).count() == 1
    assert Parent.all_objects.filter(organization=org_b).count() == 1


def test_admission_other_school_section_rejected(org_a, org_b, make_client):
    c = make_client(org_a, 'school_admin')
    r = c.post(URL, body(make_section(org_b)), format='json')
    assert r.status_code == 400
    assert Student.all_objects.count() == 0


def test_admission_missing_dob_is_400(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    data = body(make_section(org_a))
    del data['date_of_birth']
    assert c.post(URL, data, format='json').status_code == 400


def test_admission_same_phone_twice_is_400(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    p = dict(first_name='Pa', last_name='Rent', relation='father', phone='9222222222', email='a@x.com')
    q = dict(p, relation='mother', first_name='Ma', email='b@x.com')
    r = c.post(URL, body(make_section(org_a), parents=[p, q]), format='json')
    assert r.status_code == 400
    assert Student.all_objects.count() == 0


def test_admission_number_sequence_passes_999(org_a, make_client):
    from datetime import datetime
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    SchoolSettings.all_objects.create(organization=org_a, admission_number_prefix='SVP')
    yp = f"SVP{str(datetime.now().year)[-2:]}"
    make_student(org_a, sec, adm=f'{yp}999')
    r1 = c.post(URL, body(sec, parents=[dict(first_name='a', last_name='b', relation='father', phone='9333333331')]), format='json')
    assert r1.status_code == 201, r1.content
    assert r1.data['admission_number'] == f'{yp}1000'
    r2 = c.post(URL, body(sec, parents=[dict(first_name='a', last_name='b', relation='father', phone='9333333332')], confirm_not_duplicate=True), format='json')
    assert r2.data['admission_number'] == f'{yp}1001'


def test_admission_roles(org_a, make_client):
    sec = make_section(org_a)
    for role in ('student', 'parent'):
        assert make_client(org_a, role).post(URL, body(sec), format='json').status_code == 403
    assert make_client(org_a, 'school_staff').post(URL, body(sec), format='json').status_code == 201


def test_admission_no_school_resolved_fails_closed(org_a, anon_client):
    assert anon_client.post(URL, {}, format='json').status_code in (401, 403)
