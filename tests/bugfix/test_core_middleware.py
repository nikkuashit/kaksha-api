"""Core bug fixes: global tenant-membership safeguard, must_change_password, single JWT auth."""
import pytest
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import UserProfile
from tests.bugfix.conftest import PASSWORD


def _headerless(client):
    """Same user, no X-Org-Slug (what the mobile app sends)."""
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(client.user).access_token}')
    c.user = client.user
    return c


def test_user_of_school_a_asking_for_school_b_gets_403(make_client, org_a, org_b):  # API-TEN-F62
    c = make_client(org_a, 'school_admin', header_org=org_b)
    for url in ('/accounts/users/', '/tenants/my-organization/', '/id-cards/'):
        r = c.get(url)
        assert r.status_code == 403, url
        assert r.json()['code'] == 'organization_mismatch'


def test_matching_school_is_fine(make_client, org_a):
    assert make_client(org_a, 'school_admin').get('/accounts/users/').status_code == 200


def test_no_header_places_user_in_own_school(make_client, org_a, org_b):
    c = _headerless(make_client(org_a, 'school_admin'))
    r = c.get('/tenants/my-organization/')
    assert r.status_code == 200
    assert r.json()['organization']['slug'] == org_a.slug


def test_no_header_scopes_row_queries_to_own_school(make_client, org_a, org_b):
    from academics.models import Student
    make_client(org_b, 'school_admin')
    # context var is set: the scoped manager sees only school A inside the request
    c = _headerless(make_client(org_a, 'school_admin'))
    r = c.get('/accounts/users/')
    assert r.status_code == 200
    assert all(u['username'].startswith('school_admin-school-a') or 'school-a' in u['username'] for u in r.json())


def test_non_super_admin_without_school_gets_403(make_client, org_a):
    c = make_client(org_a, 'school_admin')
    UserProfile.objects.filter(pk=c.profile.pk).update(organization=None)
    r = c.get('/accounts/users/')
    assert r.status_code == 403 and r.json()['code'] == 'no_organization'
    r = _headerless(c).get('/accounts/users/')
    assert r.status_code == 403


def test_user_without_profile_gets_403(org_a, django_user_model):
    u = django_user_model.objects.create_user('noprofile', password=PASSWORD)
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(u).access_token}', HTTP_X_ORG_SLUG=org_a.slug)
    assert c.get('/accounts/users/').status_code == 403


def test_inactive_school_user_gets_403(make_client, org_a):
    c = make_client(org_a, 'school_staff')
    org_a.is_active = False
    org_a.save()
    assert c.get('/accounts/roles/').status_code == 403


def test_super_admin_never_restricted(make_client, org_a, org_b):
    sa = make_client(org_a, 'super_admin')
    assert sa.get('/accounts/users/').status_code == 200
    sa.credentials(HTTP_AUTHORIZATION=sa._credentials['HTTP_AUTHORIZATION'], HTTP_X_ORG_SLUG=org_b.slug)
    assert sa.get('/tenants/my-organization/').json()['organization']['slug'] == org_b.slug
    assert _headerless(sa).get('/tenants/organizations/').status_code == 200


def test_requests_without_jwt_are_untouched(anon_client, org_b):
    assert anon_client.get('/tenants/branding/').status_code == 200
    anon_client.credentials(HTTP_X_ORG_SLUG=org_b.slug)
    assert anon_client.get('/tenants/branding/').json()['organization']['slug'] == org_b.slug


def test_stale_token_with_wrong_school_can_still_reach_public_pages(make_client, org_a, org_b):
    c = make_client(org_a, 'school_admin', header_org=org_b)
    assert c.get('/tenants/branding/').status_code == 200


def test_jwt_is_authenticated_only_once_per_request(make_client, org_a, monkeypatch):
    import accounts.authentication as auth
    calls = []
    real = auth.JWTAuthentication

    class Counting(real):
        def authenticate(self, request):
            calls.append(1)
            return super().authenticate(request)

    monkeypatch.setattr(auth, 'JWTAuthentication', Counting)
    c = make_client(org_a, 'school_admin')
    # POST runs TenantMiddleware AND BlockDemoWritesMiddleware
    c.post('/accounts/users/change-password/', {}, format='json')
    assert len(calls) == 1


# ---- must_change_password (API-AUTH-F06) ----

@pytest.fixture
def forced(make_client, org_a):
    c = make_client(org_a, 'school_admin')
    UserProfile.objects.filter(pk=c.profile.pk).update(must_change_password=True)
    return c


def test_must_change_password_blocks_everything_else(forced):
    for url in ('/accounts/users/', '/accounts/roles/', '/tenants/my-organization/'):
        r = forced.get(url)
        assert r.status_code == 403, url
        assert r.json()['code'] == 'password_change_required'
    r = forced.post('/accounts/users/', {}, format='json')
    assert r.status_code == 403 and r.json()['code'] == 'password_change_required'


def test_must_change_password_allows_user_endpoint_and_change(forced):
    assert forced.get('/auth/user/').status_code == 200
    assert forced.get('/auth/user/').json()['must_change_password'] is True
    r = forced.post('/accounts/users/change-password/', {'new_password': 'Sturdy#Pass-7391x'}, format='json')
    assert r.status_code == 200, r.content
    assert forced.get('/accounts/users/').status_code == 200


def test_must_change_password_allows_login_and_refresh(forced, anon_client):
    login = anon_client.post('/auth/login/', {'username': forced.user.username, 'password': PASSWORD}, format='json')
    assert login.status_code == 200
    forced.credentials(HTTP_AUTHORIZATION=forced._credentials['HTTP_AUTHORIZATION'])
    assert forced.post('/auth/token/refresh/', {'refresh': login.data['refresh']}, format='json').status_code == 200
