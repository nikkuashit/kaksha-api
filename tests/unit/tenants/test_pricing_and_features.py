"""
Regression tests for the feature-flag + pricing modules built for the
SaaS conversion. These pin down the exact business rules given by the
user: ₹10/student, 18% GST capped at ₹50, amount_payable always 0 (no
payment gateway yet), and add-on modules hard-blocked at the API when a
plan doesn't include them (except for super_admin, who manages every
tenant regardless of its plan).
"""
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from tenants.models import Organization, SubscriptionPlan, Subscription
from tenants.pricing import calculate_pricing
from tenants.features import organization_has_feature
from accounts.models import UserProfile
from tests.factories import StudentFactory

User = get_user_model()


class TestPricingCalculator:
    def test_zero_students(self):
        result = calculate_pricing(0)
        assert result['subtotal'] == Decimal('0.00')
        assert result['gst_amount'] == Decimal('0.00')
        assert result['calculated_total'] == Decimal('0.00')
        assert result['amount_payable'] == Decimal('0.00')

    def test_below_gst_cap(self):
        # 14 students: subtotal 140, 18% = 25.20 (under the 50 cap)
        result = calculate_pricing(14)
        assert result['subtotal'] == Decimal('140.00')
        assert result['gst_amount'] == Decimal('25.20')
        assert result['calculated_total'] == Decimal('165.20')

    def test_gst_capped_at_50(self):
        # 300 students: subtotal 3000, 18% would be 540 - must cap at 50
        result = calculate_pricing(300)
        assert result['subtotal'] == Decimal('3000.00')
        assert result['gst_amount'] == Decimal('50.00')
        assert result['calculated_total'] == Decimal('3050.00')

    def test_amount_payable_always_zero(self):
        for n in [0, 1, 50, 1000]:
            assert calculate_pricing(n)['amount_payable'] == Decimal('0.00')
            assert calculate_pricing(n)['billing_enabled'] is False


@pytest.mark.django_db
class TestFeatureFlags:
    def test_no_subscription_defaults_open(self):
        org = Organization.objects.create(name='No Sub', slug='no-sub', email='x@example.com')
        assert organization_has_feature(org, 'transport') is True

    def test_disabled_feature_returns_false(self):
        org = Organization.objects.create(name='Restricted', slug='restricted', email='x@example.com')
        plan = SubscriptionPlan.objects.create(
            name='Basic', slug='basic-restricted', price=0,
            features={'transport': False, 'hr': True},
        )
        Subscription.objects.create(
            organization=org, plan=plan, status='active',
            start_date='2026-01-01', end_date='2026-12-31',
        )
        assert organization_has_feature(org, 'transport') is False
        assert organization_has_feature(org, 'hr') is True


@pytest.mark.django_db
@pytest.mark.integration
class TestFeatureGatingAPI:
    def _org_with_feature(self, feature_enabled: bool):
        org = Organization.objects.create(name='Gated Org', slug='gated-org', email='x@example.com')
        plan = SubscriptionPlan.objects.create(
            name='Plan', slug='gated-plan', price=0,
            features={'transport': feature_enabled},
        )
        Subscription.objects.create(
            organization=org, plan=plan, status='active',
            start_date='2026-01-01', end_date='2026-12-31',
        )
        return org

    def _client_for(self, org, role='school_admin'):
        user = User.objects.create_user(username=f'{org.slug}-user', password='Test@123', is_staff=True)
        UserProfile.objects.create(user=user, role=role, organization=org)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
        return client

    def test_module_blocked_when_feature_disabled(self):
        org = self._org_with_feature(False)
        client = self._client_for(org)
        response = client.get('/transport/vehicles/', HTTP_X_ORG_SLUG=org.slug)
        assert response.status_code == 403

    def test_module_allowed_when_feature_enabled(self):
        org = self._org_with_feature(True)
        client = self._client_for(org)
        response = client.get('/transport/vehicles/', HTTP_X_ORG_SLUG=org.slug)
        assert response.status_code == 200

    def test_super_admin_bypasses_feature_gate(self):
        org = self._org_with_feature(False)
        admin_user = User.objects.create_user(username='platform-admin', password='Test@123', is_staff=True)
        UserProfile.objects.create(user=admin_user, role='super_admin', organization=None)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(admin_user).access_token}')
        response = client.get('/transport/vehicles/', HTTP_X_ORG_SLUG=org.slug)
        assert response.status_code == 200

    def test_pricing_endpoint_reflects_active_student_count(self):
        org = self._org_with_feature(True)
        StudentFactory(organization=org, status='active')
        StudentFactory(organization=org, status='active')
        client = self._client_for(org)
        response = client.get(f'/tenants/organizations/{org.id}/pricing/', HTTP_X_ORG_SLUG=org.slug)
        # Non-super_admin, non-matching-IsSuperAdmin -> the org-management
        # endpoint itself is super_admin-only, so a school_admin gets 403
        # here; that's correct (they're not platform staff). Verify the
        # user-facing equivalent instead.
        assert response.status_code == 403

        my_org_response = client.get('/tenants/my-organization/', HTTP_X_ORG_SLUG=org.slug)
        assert my_org_response.status_code == 200
        assert my_org_response.data['pricing']['student_count'] == 2
        assert my_org_response.data['pricing']['subtotal'] == Decimal('20.00')
