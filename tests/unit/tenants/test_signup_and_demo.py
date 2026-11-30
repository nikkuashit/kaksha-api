"""
Regression tests for the public signup + interactive demo flow.
"""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from tenants.models import Organization
from tenants.demo import get_or_create_demo_environment, DEMO_ORG_SLUG

User = get_user_model()


@pytest.mark.django_db
@pytest.mark.integration
class TestSignup:
    def _payload(self, **overrides):
        payload = {
            'first_name': 'Priya', 'last_name': 'Verma', 'email': 'priya@newschool.edu',
            'username': 'priya.newschool', 'password': 'SecurePass123!',
            'organization_name': 'New Horizon School', 'slug': 'new-horizon',
            'school_name': 'New Horizon School', 'address_line1': '55 Park Ave',
            'city': 'Mumbai', 'state': 'Maharashtra', 'postal_code': '400001',
        }
        payload.update(overrides)
        return payload

    def test_signup_creates_org_and_logs_in_immediately(self):
        client = APIClient()
        response = client.post('/tenants/signup/', self._payload(), format='json')

        assert response.status_code == 201
        assert response.data['access']
        assert response.data['user']['role'] == 'school_admin'
        assert response.data['organization']['slug'] == 'new-horizon'

        org = Organization.objects.get(slug='new-horizon')
        assert org.school is not None
        assert org.subscription.status == 'trial'
        assert User.objects.get(username='priya.newschool').profile.organization_id == org.id

    def test_duplicate_slug_rejected(self):
        client = APIClient()
        client.post('/tenants/signup/', self._payload(), format='json')
        response = client.post(
            '/tenants/signup/',
            self._payload(username='someone.else', email='other@example.com'),
            format='json',
        )
        assert response.status_code == 400
        assert 'slug' in response.data

    def test_duplicate_username_rejected(self):
        client = APIClient()
        client.post('/tenants/signup/', self._payload(), format='json')
        response = client.post(
            '/tenants/signup/',
            self._payload(slug='another-school', email='other@example.com'),
            format='json',
        )
        assert response.status_code == 400
        assert 'username' in response.data


@pytest.mark.django_db
@pytest.mark.integration
class TestDemoLogin:
    def test_demo_login_self_provisions_and_returns_token(self):
        client = APIClient()
        response = client.post('/tenants/demo-login/', format='json')

        assert response.status_code == 200
        assert response.data['is_demo'] is True
        assert response.data['organization']['slug'] == DEMO_ORG_SLUG
        assert response.data['access']

    def test_demo_login_is_idempotent(self):
        org1, user1 = get_or_create_demo_environment()
        org2, user2 = get_or_create_demo_environment()
        assert org1.id == org2.id
        assert user1.id == user2.id

    def test_demo_account_can_read_but_not_write(self):
        organization, demo_user = get_or_create_demo_environment()
        client = APIClient()
        response = client.post('/tenants/demo-login/', format='json')
        token = response.data['access']
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

        read_response = client.get('/academics/students/', HTTP_X_ORG_SLUG=organization.slug)
        assert read_response.status_code == 200

        write_response = client.post(
            '/academics/students/',
            {
                'first_name': 'Hacker', 'last_name': 'Test', 'gender': 'male',
                'date_of_birth': '2015-01-01', 'address_line1': 'x', 'city': 'x',
                'state': 'x', 'postal_code': '000000', 'admission_date': '2026-01-01',
                'admission_number': 'HACK001',
            },
            HTTP_X_ORG_SLUG=organization.slug,
            format='json',
        )
        assert write_response.status_code == 403

    def test_non_demo_account_writes_are_unaffected(self):
        """Sanity check the middleware doesn't block real accounts."""
        organization = Organization.objects.create(
            name='Real School', slug='real-school-writes', email='x@example.com'
        )
        from accounts.models import UserProfile
        user = User.objects.create_user(username='real-admin', password='Test@123', is_staff=True)
        UserProfile.objects.create(user=user, role='school_admin', organization=organization, is_demo=False)

        client = APIClient()
        from rest_framework_simplejwt.tokens import RefreshToken
        token = str(RefreshToken.for_user(user).access_token)
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

        response = client.post(
            '/academics/students/',
            {
                'first_name': 'Real', 'last_name': 'Student', 'gender': 'male',
                'date_of_birth': '2015-01-01', 'address_line1': 'x', 'city': 'x',
                'state': 'x', 'postal_code': '000000', 'admission_date': '2026-01-01',
                'admission_number': 'REAL001',
            },
            HTTP_X_ORG_SLUG=organization.slug,
            format='json',
        )
        assert response.status_code != 403
