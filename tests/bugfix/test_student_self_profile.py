"""A student can read their own profile and change only their contact details."""
import pytest

from .acad_people_helpers import make_section, make_student

URL = '/academics/students/me/'


def _student_client(org, make_client):
    c = make_client(org, 'student')
    s = make_student(org, user_profile=c.profile)
    return c, s


@pytest.mark.django_db
def test_student_reads_own_profile(org_a, make_client):
    c, s = _student_client(org_a, make_client)
    r = c.get(URL)
    assert r.status_code == 200
    assert r.data['id'] == str(s.id)
    assert r.data['admission_number'] == s.admission_number
    assert r.data['grade_name'] and r.data['section_name'] and r.data['academic_year_name']
    assert 'fee' not in ' '.join(r.data.keys()).lower()


@pytest.mark.django_db
def test_student_can_change_phone_and_address_only(org_a, make_client):
    c, s = _student_client(org_a, make_client)
    r = c.patch(URL, {'phone': '+91 98765 43210', 'address_line1': '12 New Road',
                      'first_name': 'Hacker', 'admission_number': 'ZZZ', 'status': 'inactive',
                      'current_section': str(make_section(org_a).id)}, format='json')
    assert r.status_code == 200, r.content
    s.refresh_from_db()
    assert s.phone == '+91 98765 43210'
    assert s.address_line1 == '12 New Road'
    assert s.first_name == 'Stu'            # untouched
    assert s.admission_number != 'ZZZ'      # untouched
    assert s.status == 'active'             # untouched
    assert str(s.current_section_id) != r.data.get('current_section')


@pytest.mark.django_db
def test_bad_phone_is_rejected(org_a, make_client):
    c, s = _student_client(org_a, make_client)
    r = c.patch(URL, {'phone': 'call me maybe'}, format='json')
    assert r.status_code == 400
    s.refresh_from_db()
    assert s.phone == ''


@pytest.mark.django_db
def test_blank_required_address_is_rejected(org_a, make_client):
    c, s = _student_client(org_a, make_client)
    assert c.patch(URL, {'address_line1': ''}, format='json').status_code == 400


@pytest.mark.django_db
@pytest.mark.parametrize('role', ['parent', 'school_staff', 'school_admin'])
def test_only_students_can_use_the_endpoint(org_a, make_client, role):
    c = make_client(org_a, role)
    assert c.get(URL).status_code == 403
    assert c.patch(URL, {'phone': '123456'}, format='json').status_code == 403


@pytest.mark.django_db
def test_student_without_a_record_gets_404(org_a, make_client):
    c = make_client(org_a, 'student')
    assert c.get(URL).status_code == 404


@pytest.mark.django_db
def test_anonymous_is_rejected(anon_client):
    assert anon_client.get(URL).status_code in (401, 403)


@pytest.mark.django_db
def test_students_still_cannot_use_the_staff_endpoint(org_a, make_client):
    c, s = _student_client(org_a, make_client)
    assert c.get(f'/academics/students/{s.id}/').status_code == 403
    assert c.patch(f'/academics/students/{s.id}/', {'phone': '1'}, format='json').status_code == 403


@pytest.mark.django_db
def test_two_students_never_see_each_other(org_a, make_client):
    c1, s1 = _student_client(org_a, make_client)
    c2, s2 = _student_client(org_a, make_client)
    assert c1.get(URL).data['id'] == str(s1.id)
    assert c2.get(URL).data['id'] == str(s2.id)


@pytest.mark.django_db
def test_student_sees_only_their_own_guardians(org_a, make_client):
    from .acad_people_helpers import link, make_parent
    c, s = _student_client(org_a, make_client)
    mum = make_parent(org_a, first_name='Sita', last_name='Rao', relation='mother', phone='9000000001')
    link(s, mum, primary=True)
    stranger = make_parent(org_a, first_name='Not', last_name='Related', relation='father')
    other = make_student(org_a)
    link(other, stranger)
    r = c.get(URL)
    assert r.status_code == 200
    names = [g['name'] for g in r.data['guardians']]
    assert names == ['Sita Rao']
    assert r.data['guardians'][0]['relation'] == 'mother'
    assert r.data['guardians'][0]['phone'] == '9000000001'
