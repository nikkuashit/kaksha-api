"""
Integration-test setup for the academics API.

These suites build their data with factories that predate multi-tenancy, so
rows are created without a school. Every school-scoped endpoint now (rightly)
hides such rows and rejects users who aren't in the school, so here we:

* give every school-scoped row created during a test the shared test school
  (`pre_save` hook below), and
* make `admin_client` a real school admin of that school, sending its
  `X-Org-Slug` header.
"""
import pytest
from django.contrib.auth import get_user_model
from django.db.models.signals import pre_save
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import UserProfile
from tenants.models import Organization
from tenants.models import TenantScopedModel

User = get_user_model()
TEST_SCHOOL_SLUG = 'integration-school'


def _school():
    org, _ = Organization.objects.get_or_create(
        slug=TEST_SCHOOL_SLUG,
        defaults={'name': 'Integration School', 'email': 'integration@example.com'},
    )
    return org


@pytest.fixture(autouse=True)
def default_school_for_rows(db):
    school = _school()

    def assign(sender, instance, **kwargs):
        if isinstance(instance, TenantScopedModel) and instance.organization_id is None:
            instance.organization = school

    pre_save.connect(assign, dispatch_uid='integration-default-school')
    yield school
    pre_save.disconnect(dispatch_uid='integration-default-school')


@pytest.fixture
def admin_user(db, default_school):
    user = User.objects.create_user(username='integration-admin', password='adminpass123',
                                    email='integration-admin@example.com')
    profile = UserProfile(user=user, role='school_admin', organization=default_school)
    profile._skip_student_signal = True
    profile._skip_parent_signal = True
    profile.save()
    return user


@pytest.fixture
def admin_client(admin_user, default_school):
    client = APIClient()
    token = RefreshToken.for_user(admin_user).access_token
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}', HTTP_X_ORG_SLUG=default_school.slug)
    return client


@pytest.fixture
def default_school(default_school_for_rows):
    return default_school_for_rows
