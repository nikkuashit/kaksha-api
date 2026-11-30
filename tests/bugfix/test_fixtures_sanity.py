"""Sanity checks for the shared bug-fix fixtures themselves."""
from accounts.models import UserProfile


def test_make_client_authenticates_into_the_right_school(org_a, make_client):
    client = make_client(org_a, 'school_admin')
    response = client.get('/tenants/my-organization/')
    assert response.status_code == 200
    assert response.data['organization']['slug'] == 'school-a'


def test_student_client_creates_no_student_row(org_a, make_client):
    from academics.models import Student
    make_client(org_a, 'student')
    assert Student.all_objects.count() == 0


def test_super_admin_has_no_organization(org_a, make_client):
    client = make_client(org_a, 'super_admin')
    assert client.profile.organization is None
    assert client.user.is_superuser


def test_anon_client_is_unauthenticated(anon_client):
    assert anon_client.get('/tenants/my-organization/').status_code in (401, 403)
