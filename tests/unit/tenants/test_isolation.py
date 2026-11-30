"""
Regression tests for multi-tenant data isolation (tenants app Phase 1).

These exist specifically to catch a future change that accidentally
re-opens cross-tenant data leakage - the failure mode here is severe
(one school seeing another school's students), so this is worth pinning
down explicitly rather than relying on incidental coverage elsewhere.
"""
import pytest
from django.contrib.auth import get_user_model
from rest_framework_simplejwt.tokens import RefreshToken

from tenants.models import Organization
from accounts.models import UserProfile
from academics.models import Student
from tests.factories import StudentFactory

User = get_user_model()


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name='School A', slug='school-a', email='a@example.com')


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name='School B', slug='school-b', email='b@example.com')


def _client_for(org, role='school_admin', is_staff=True):
    from rest_framework.test import APIClient

    user = User.objects.create_user(
        username=f'{org.slug}-admin', password='Test@123', is_staff=is_staff
    )
    UserProfile.objects.create(user=user, role=role, organization=org)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
    return client


@pytest.mark.django_db
@pytest.mark.integration
class TestTenantIsolation:
    def test_student_list_is_scoped_to_organization(self, org_a, org_b):
        StudentFactory(organization=org_a, admission_number='A001')
        StudentFactory(organization=org_b, admission_number='B001')

        client_a = _client_for(org_a)
        response = client_a.get('/academics/students/', HTTP_X_ORG_SLUG=org_a.slug)

        assert response.status_code == 200
        admission_numbers = [s['admission_number'] for s in response.data.get('results', response.data)]
        assert 'A001' in admission_numbers
        assert 'B001' not in admission_numbers

    def test_cross_tenant_header_is_denied(self, org_a, org_b):
        """A valid token for org_b must not be usable against org_a's tenant header."""
        client_b = _client_for(org_b)
        response = client_b.get('/academics/students/', HTTP_X_ORG_SLUG=org_a.slug)

        assert response.status_code == 403

    def test_unscoped_manager_still_sees_everything(self, org_a, org_b):
        """Sanity check: the escape hatch (all_objects / no request context)
        is genuinely unfiltered, for admin/scripts - only IsSameTenant, not
        the manager, is responsible for failing closed on API requests."""
        StudentFactory(organization=org_a, admission_number='A002')
        StudentFactory(organization=org_b, admission_number='B002')

        assert Student.all_objects.filter(admission_number__in=['A002', 'B002']).count() == 2
