"""Per-school feature switches: toggling one school must not change the shared plan or other schools."""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import UserProfile
from tenants.features import FEATURE_KEYS, organization_has_feature
from tenants.models import Organization, Subscription, SubscriptionPlan

User = get_user_model()
pytestmark = pytest.mark.django_db


def _org(slug, plan, status='active'):
    org = Organization.objects.create(name=slug, slug=slug, email=f'{slug}@example.com')
    Subscription.objects.create(organization=org, plan=plan, status=status,
                                start_date='2026-01-01', end_date='2027-12-31')
    return org


def _client(role, org=None, name='u'):
    user = User.objects.create_user(username=f'{name}-{role}', password='x', is_staff=(role == 'super_admin'))
    UserProfile.objects.create(user=user, role=role, organization=org)
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
    return c


@pytest.fixture
def plan():
    return SubscriptionPlan.objects.create(name='Shared', slug='shared-plan', price=0,
                                           features={k: True for k in FEATURE_KEYS})


def test_toggle_affects_only_that_school_not_the_plan(plan):
    a, b = _org('school-a', plan), _org('school-b', plan)
    sa = _client('super_admin')
    r = sa.patch(f'/tenants/organizations/{a.id}/features/', {'features': {'transport': False}}, format='json')
    assert r.status_code == 200
    assert r.json()['features']['transport'] is False and r.json()['overrides'] == {'transport': False}
    assert r.json()['plan_features']['transport'] is True
    assert organization_has_feature(a, 'transport') is False
    assert organization_has_feature(b, 'transport') is True
    plan.refresh_from_db()
    assert plan.features['transport'] is True


def test_toggles_accumulate_and_null_clears(plan):
    a = _org('school-a', plan)
    sa = _client('super_admin')
    url = f'/tenants/organizations/{a.id}/features/'
    sa.patch(url, {'features': {'transport': False}}, format='json')
    sa.patch(url, {'features': {'library': False}}, format='json')
    got = sa.get(url).json()
    assert got['features']['transport'] is False and got['features']['library'] is False
    r = sa.patch(url, {'features': {'transport': None}}, format='json')
    assert r.json()['features']['transport'] is True and 'transport' not in r.json()['overrides']


def test_override_can_enable_a_feature_the_plan_lacks():
    plan = SubscriptionPlan.objects.create(name='Basic', slug='basic-plan', price=0, features={'hr': False})
    a = _org('school-a', plan)
    _client('super_admin').patch(f'/tenants/organizations/{a.id}/features/', {'features': {'hr': True}}, format='json')
    assert organization_has_feature(a, 'hr') is True


def test_lapsed_subscription_still_blocks_everything(plan):
    a = _org('school-a', plan, status='suspended')
    a.subscription.feature_overrides = {'transport': True}
    a.subscription.save()
    assert organization_has_feature(a, 'transport') is False


def test_gate_follows_the_override_at_the_api(plan):
    a = _org('school-a', plan)
    school = _client('school_admin', a, 'a')
    assert school.get('/transport/vehicles/', HTTP_X_ORG_SLUG=a.slug).status_code == 200
    _client('super_admin').patch(f'/tenants/organizations/{a.id}/features/', {'features': {'transport': False}}, format='json')
    assert school.get('/transport/vehicles/', HTTP_X_ORG_SLUG=a.slug).status_code == 403


def test_validation_and_permissions(plan):
    a = _org('school-a', plan)
    url = f'/tenants/organizations/{a.id}/features/'
    sa = _client('super_admin')
    assert sa.patch(url, {'features': {'nonsense': True}}, format='json').status_code == 400
    assert sa.patch(url, {'features': {'transport': 'yes'}}, format='json').status_code == 400
    assert sa.patch(url, {'features': {}}, format='json').status_code == 400
    assert sa.patch(url, {}, format='json').status_code == 400
    for role in ('school_admin', 'school_staff', 'parent'):
        c = _client(role, a, role)
        assert c.get(url, HTTP_X_ORG_SLUG=a.slug).status_code == 403
        assert c.patch(url, {'features': {'transport': False}}, format='json', HTTP_X_ORG_SLUG=a.slug).status_code == 403
    assert Subscription.objects.get(organization=a).feature_overrides == {}


def test_org_without_subscription_returns_404(plan):
    org = Organization.objects.create(name='Bare', slug='bare', email='b@example.com')
    assert _client('super_admin').get(f'/tenants/organizations/{org.id}/features/').status_code == 404
