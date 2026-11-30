"""
Regression tests: the /accounts/users/ endpoint must be scoped to the
requesting user's own organization. school_admin/school_staff must never
see or fetch another organization's users; only super_admin sees across
all orgs. New users created (via the API or bulk import) must be scoped
to the creating user's own organization.
"""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken
from accounts.models import UserProfile
from tenants.models import Organization

User = get_user_model()


@pytest.mark.django_db
def test_org_admin_sees_only_own_org_users():
    org_a = Organization.objects.create(name='School A', slug='school-a', email='a@example.com')
    org_b = Organization.objects.create(name='School B', slug='school-b', email='b@example.com')

    admin_a = User.objects.create_user(username='admin-a', password='Test@123', is_staff=True)
    UserProfile.objects.create(user=admin_a, role='school_admin', organization=org_a)

    staff_a = User.objects.create_user(username='staff-a', password='Test@123', is_staff=True)
    UserProfile.objects.create(user=staff_a, role='school_staff', organization=org_a)

    admin_b = User.objects.create_user(username='admin-b', password='Test@123', is_staff=True)
    UserProfile.objects.create(user=admin_b, role='school_admin', organization=org_b)

    token = str(RefreshToken.for_user(admin_a).access_token)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
    resp = client.get('/accounts/users/', HTTP_X_ORG_SLUG=org_a.slug)

    assert resp.status_code == 200, resp.content
    usernames = {u['username'] for u in resp.data}
    assert usernames == {'admin-a', 'staff-a'}, f"leaked cross-org users: {usernames}"


@pytest.mark.django_db
def test_org_admin_cannot_retrieve_other_org_user_by_id():
    org_a = Organization.objects.create(name='School A', slug='school-a2', email='a2@example.com')
    org_b = Organization.objects.create(name='School B', slug='school-b2', email='b2@example.com')

    admin_a = User.objects.create_user(username='admin-a2', password='Test@123', is_staff=True)
    UserProfile.objects.create(user=admin_a, role='school_admin', organization=org_a)

    staff_b = User.objects.create_user(username='staff-b2', password='Test@123', is_staff=True)
    UserProfile.objects.create(user=staff_b, role='school_staff', organization=org_b)

    token = str(RefreshToken.for_user(admin_a).access_token)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
    resp = client.get(f'/accounts/users/{staff_b.pk}/', HTTP_X_ORG_SLUG=org_a.slug)

    assert resp.status_code == 404


@pytest.mark.django_db
def test_super_admin_sees_all_orgs_users():
    org_a = Organization.objects.create(name='School A', slug='school-a3', email='a3@example.com')
    org_b = Organization.objects.create(name='School B', slug='school-b3', email='b3@example.com')

    super_admin = User.objects.create_user(username='super-3', password='Test@123', is_staff=True, is_superuser=True)
    UserProfile.objects.create(user=super_admin, role='super_admin', organization=None)

    admin_a = User.objects.create_user(username='admin-a3', password='Test@123', is_staff=True)
    UserProfile.objects.create(user=admin_a, role='school_admin', organization=org_a)
    admin_b = User.objects.create_user(username='admin-b3', password='Test@123', is_staff=True)
    UserProfile.objects.create(user=admin_b, role='school_admin', organization=org_b)

    token = str(RefreshToken.for_user(super_admin).access_token)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
    resp = client.get('/accounts/users/')

    assert resp.status_code == 200
    usernames = {u['username'] for u in resp.data}
    assert {'admin-a3', 'admin-b3'} <= usernames


@pytest.mark.django_db
def test_created_user_scoped_to_creating_org_admins_org():
    org_a = Organization.objects.create(name='School A', slug='school-a4', email='a4@example.com')

    admin_a = User.objects.create_user(username='admin-a4', password='Test@123', is_staff=True)
    UserProfile.objects.create(user=admin_a, role='school_admin', organization=org_a)

    token = str(RefreshToken.for_user(admin_a).access_token)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
    resp = client.post('/accounts/users/', {
        'username': 'new-staff', 'email': 'new-staff@example.com', 'password': 'Test@1234',
        'first_name': 'New', 'last_name': 'Staff', 'role': 'school_staff',
    }, format='json', HTTP_X_ORG_SLUG=org_a.slug)

    assert resp.status_code == 201, resp.content
    profile = UserProfile.objects.get(user__username='new-staff')
    assert profile.organization_id == org_a.id
