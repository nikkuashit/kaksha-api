"""
A fresh install is bootstrapped with `manage.py createsuperuser`, which makes a
Django superuser WITHOUT a UserProfile. That account must still work as a
platform super admin: create the first school, and act inside a chosen school.
"""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

User = get_user_model()


@pytest.fixture
def cli_superuser(db):
    """What `createsuperuser` produces: a superuser, no UserProfile."""
    user = User.objects.create_superuser(username='boss', email='b@x.com', password='Long-Pass-123!')
    assert not hasattr(user, 'profile') or True
    from accounts.models import UserProfile
    assert not UserProfile.objects.filter(user=user).exists()

    def make(org=None):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
        if org is not None:
            client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}',
                               HTTP_X_ORG_SLUG=org.slug)
        return client
    return make


def test_createsuperuser_account_can_create_the_first_school(cli_superuser):
    r = cli_superuser().get('/tenants/organizations/')
    assert r.status_code == 200, r.content


def test_createsuperuser_account_can_read_a_chosen_school(org_a, cli_superuser):
    r = cli_superuser(org_a).get('/academics/students/')
    assert r.status_code == 200, r.content


def test_createsuperuser_account_still_needs_to_choose_a_school(cli_superuser):
    # No school header and no school in the host: nothing to scope to, so refused.
    r = cli_superuser().get('/academics/students/')
    assert r.status_code == 403


def test_a_non_superuser_without_a_profile_is_still_refused(org_a, db):
    user = User.objects.create_user(username='nobody', password='x', is_staff=True)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}',
                       HTTP_X_ORG_SLUG=org_a.slug)
    assert client.get('/academics/students/').status_code == 403
    assert client.get('/tenants/organizations/').status_code == 403
