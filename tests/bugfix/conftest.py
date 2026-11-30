"""
Shared fixtures for the bug-fix regression tests (tests/bugfix/test_*.py).

    def test_parent_cannot_collect_payment(org_a, make_client):
        parent = make_client(org_a, 'parent')
        admin  = make_client(org_a, 'school_admin')
        ...

`make_client(org, role)` returns an authenticated APIClient whose user has a
UserProfile in `org` with that role, sending `X-Org-Slug: <org.slug>`.
Useful options:

    make_client(org_a, 'school_admin', header_org=org_b)   # logged into A, asking for B's data
    make_client(org_a, 'school_staff', is_staff=True)      # teacher who also has Django is_staff
    client.user / client.profile                           # the created objects

Student/parent profiles are created with the auto-create signals disabled,
so no Student/Parent row is created behind your back.
"""
import itertools

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import UserProfile
from tenants.models import Organization

User = get_user_model()
_counter = itertools.count(1)

PASSWORD = 'Test@12345'


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name='School A', slug='school-a', email='a@example.com', city='Korba')


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name='School B', slug='school-b', email='b@example.com', city='Raipur')


@pytest.fixture
def make_client(db):
    def _make(org, role='school_admin', *, header_org=None, is_staff=None, **user_kwargs):
        n = next(_counter)
        username = f'{role}-{org.slug}-{n}'
        user = User.objects.create_user(
            username=username,
            password=PASSWORD,
            email=f'{username}@example.com',
            is_staff=(role == 'super_admin') if is_staff is None else is_staff,
            is_superuser=(role == 'super_admin'),
            **user_kwargs,
        )
        profile = UserProfile(
            user=user,
            role=role,
            organization=None if role == 'super_admin' else org,
        )
        profile._skip_student_signal = True
        profile._skip_parent_signal = True
        profile.save()
        client = APIClient()
        token = RefreshToken.for_user(user).access_token
        client.credentials(
            HTTP_AUTHORIZATION=f'Bearer {token}',
            HTTP_X_ORG_SLUG=(header_org or org).slug,
        )
        client.user = user
        client.profile = profile
        return client

    return _make


@pytest.fixture
def anon_client(org_a):
    client = APIClient()
    client.credentials(HTTP_X_ORG_SLUG=org_a.slug)
    return client
