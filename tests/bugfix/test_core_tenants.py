"""Core bug fixes: signup, demo, organization create, feature gating, my-organization."""
from datetime import date, timedelta

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from tenants.features import organization_has_feature
from tenants.models import Organization, Subscription, SubscriptionPlan

User = get_user_model()


def _signup(**over):
    data = {
        'first_name': 'Asha', 'last_name': 'Rao', 'email': 'asha@example.org', 'username': 'asha',
        'password': 'Sturdy#Pass-7391x', 'organization_name': 'Asha School', 'slug': 'asha-school',
        'school_name': 'Asha School', 'address_line1': '1 Road', 'city': 'Korba', 'state': 'CG',
        'postal_code': '495677',
    }
    data.update(over)
    return data


@pytest.fixture
def anon(db):
    return APIClient()


def test_signup_admin_is_not_staff(anon):  # API-TEN-F19
    r = anon.post('/tenants/signup/', _signup(), format='json')
    assert r.status_code == 201, r.content
    u = User.objects.get(username='asha')
    assert not u.is_staff and not u.is_superuser
    assert u.profile.role == 'school_admin'
    assert r.json()['user']['organization']['slug'] == 'asha-school'


def test_signup_admin_cannot_reach_platform_endpoints(anon):
    r = anon.post('/tenants/signup/', _signup(), format='json')
    anon.credentials(HTTP_AUTHORIZATION=f"Bearer {r.json()['access']}")
    assert anon.get('/tenants/organizations/').status_code == 403


def test_demo_user_is_not_staff(anon):  # API-TEN-F18
    r = anon.post('/tenants/demo-login/')
    assert r.status_code == 200
    u = User.objects.get(username='demo_viewer')
    assert not u.is_staff and not u.is_superuser
    assert u.profile.is_demo


@pytest.mark.parametrize('slug', ['api', 'www', 'admin', 'static'])
def test_signup_rejects_reserved_slug(anon, slug):  # API-TEN-F25
    r = anon.post('/tenants/signup/', _signup(slug=slug), format='json')
    assert r.status_code == 400 and 'slug' in r.json()
    assert not Organization.objects.filter(slug=slug).exists()


def test_signup_rejects_uppercase_slug(anon):  # API-TEN-F26
    r = anon.post('/tenants/signup/', _signup(slug='Asha-School'), format='json')
    assert r.status_code == 400 and 'slug' in r.json()


def test_signup_slug_unique_case_insensitively(anon, org_a):
    Organization.objects.filter(pk=org_a.pk).update(slug='Mixed-Case')
    r = anon.post('/tenants/signup/', _signup(slug='mixed-case'), format='json')
    assert r.status_code == 400 and 'slug' in r.json()


def test_signup_rejects_duplicate_email(anon, org_a):  # API-TEN-F27
    User.objects.create_user('existing', email='Asha@Example.org', password='x')
    r = anon.post('/tenants/signup/', _signup(), format='json')
    assert r.status_code == 400 and 'email' in r.json()
    assert not Organization.objects.filter(slug='asha-school').exists()


# ---- organization create ----

ORG_PAYLOAD = {
    'name': 'New School', 'slug': 'new-school', 'email': 'n@example.org',
    'school_name': 'New School', 'school_email': 'n@example.org', 'school_phone': '123',
    'address_line1': 'A', 'city': 'B', 'state': 'C', 'postal_code': '1',
}


def test_org_create_duplicate_slug_is_400(make_client, org_a):  # API-TEN-F39
    sa = make_client(org_a, 'super_admin')
    assert sa.post('/tenants/organizations/', ORG_PAYLOAD, format='json').status_code == 201
    r = sa.post('/tenants/organizations/', ORG_PAYLOAD, format='json')
    assert r.status_code == 400 and 'slug' in r.json()
    r = sa.post('/tenants/organizations/', {**ORG_PAYLOAD, 'slug': 'school-a'}, format='json')
    assert r.status_code == 400


def test_org_create_is_atomic(make_client, org_a, monkeypatch):  # API-TEN-F40
    import tenants.serializers as ser

    def boom(*a, **k):
        raise RuntimeError('subscription failed')

    monkeypatch.setattr(ser, 'create_trial_subscription', boom)
    sa = make_client(org_a, 'super_admin')
    sa.handler._force_user = None
    client = APIClient(raise_request_exception=False)
    client.credentials(**sa._credentials)
    r = client.post('/tenants/organizations/', ORG_PAYLOAD, format='json')
    assert r.status_code == 500
    assert not Organization.objects.filter(slug='new-school').exists()


def test_org_create_reserved_slug_is_400(make_client, org_a):
    sa = make_client(org_a, 'super_admin')
    assert sa.post('/tenants/organizations/', {**ORG_PAYLOAD, 'slug': 'api'}, format='json').status_code == 400


# ---- HasFeature vs subscription status (API-TEN-F60) ----

@pytest.mark.parametrize('status_, allowed', [
    ('active', True), ('trial', True), ('expired', False), ('cancelled', False), ('suspended', False),
])
def test_feature_follows_subscription_status(org_a, status_, allowed):
    plan = SubscriptionPlan.objects.create(name='P', slug='p', price=0, features={'transport': True})
    Subscription.objects.create(organization=org_a, plan=plan, status=status_,
                                start_date=date.today(), end_date=date.today() + timedelta(days=5))
    assert organization_has_feature(org_a, 'transport') is allowed


def test_has_feature_permission_blocks_lapsed_subscription(make_client, org_a):
    from tenants.permissions import HasFeature
    plan = SubscriptionPlan.objects.create(name='P', slug='p', price=0, features={'transport': True})
    Subscription.objects.create(organization=org_a, plan=plan, status='expired',
                                start_date=date.today(), end_date=date.today())
    c = make_client(org_a, 'school_admin')

    class V:
        required_feature = 'transport'

    class R:
        user = c.user
        organization = org_a

    assert HasFeature().has_permission(R, V) is False
    Subscription.objects.filter(organization=org_a).update(status='active')
    assert HasFeature().has_permission(R, V) is True


# ---- my-organization (API-TEN-F48) ----

def test_my_organization_does_not_leak_other_school(make_client, org_a, org_b):
    c = make_client(org_a, 'school_admin', header_org=org_b)
    r = c.get('/tenants/my-organization/')
    assert r.status_code == 403
    assert 'School B' not in r.content.decode()


def test_my_organization_returns_own_school(make_client, org_a, org_b):
    r = make_client(org_a, 'parent').get('/tenants/my-organization/')
    assert r.status_code == 200 and r.json()['organization']['slug'] == 'school-a'


def test_my_organization_view_ignores_resolved_other_org_for_non_super(make_client, org_a, org_b):
    """Even if the middleware were bypassed, the view itself refuses another school."""
    from rest_framework.test import APIRequestFactory, force_authenticate
    from tenants.views import MyOrganizationView
    c = make_client(org_a, 'school_admin')
    req = APIRequestFactory().get('/tenants/my-organization/')
    req.organization = org_b
    force_authenticate(req, user=c.user)
    assert MyOrganizationView.as_view()(req).status_code == 403
