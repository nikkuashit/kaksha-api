"""PATCH /accounts/users/me/ for a platform owner made with `createsuperuser` (no profile row yet)."""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import UserProfile

pytestmark = pytest.mark.django_db
URL = '/accounts/users/me/'


def owner_client():
    user = get_user_model().objects.create_superuser('boss', 'boss@example.com', 'Boss@12345')
    assert not UserProfile.objects.filter(user=user).exists()
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
    return c, user


def test_get_without_profile_includes_empty_phone():
    c, _ = owner_client()
    body = c.get(URL).json()
    assert body['role'] == 'super_admin' and body['phone'] == ''


def test_saving_a_phone_creates_the_platform_owner_profile():
    c, user = owner_client()
    r = c.patch(URL, {'first_name': 'Ashit', 'phone': '9424144355'}, format='json')
    assert r.status_code == 200 and r.json()['phone'] == '9424144355'
    profile = UserProfile.objects.get(user=user)
    assert profile.role == 'super_admin' and profile.organization_id is None and profile.phone == '9424144355'
    user.refresh_from_db()
    assert user.first_name == 'Ashit'
    # second save updates the same row
    assert c.patch(URL, {'phone': '9424144356'}, format='json').status_code == 200
    assert UserProfile.objects.filter(user=user).count() == 1


def test_hub_test_send_no_longer_reports_a_missing_phone():
    from notifications.hub import engine
    from tenants.models import Organization
    org = Organization.objects.create(name='School A', slug='school-a', email='a@example.com', city='Korba')
    c, user = owner_client()
    assert engine.send_test_message(org, user, 'sms')['error'] == 'no_phone'
    c.patch(URL, {'phone': '9424144355'}, format='json')
    user.refresh_from_db()
    assert engine.send_test_message(org, user, 'sms').get('error') != 'no_phone'


def test_a_normal_user_without_a_profile_still_cannot_create_one():
    user = get_user_model().objects.create_user('plain', 'p@example.com', 'Plain@12345')
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
    c.patch(URL, {'phone': '9424144355'}, format='json')
    assert not UserProfile.objects.filter(user=user).exists()
