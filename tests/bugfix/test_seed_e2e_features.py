"""The command that seeds the browser-suite stack: idempotent, DEBUG-only, creates every login the suite needs."""
import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

pytestmark = pytest.mark.django_db


@override_settings(DEBUG=False)
def test_refuses_without_debug():
    with pytest.raises(CommandError):
        call_command('seed_e2e_features')


@override_settings(DEBUG=True)
def test_seeds_logins_houses_and_group_idempotently(monkeypatch):
    from accounts.models import UserProfile
    from houses.models import House
    from tenants.models import GroupMembership, SchoolGroup

    monkeypatch.setenv('E2E_PASSWORD', 'Ci-Pass-123')
    call_command('seed_e2e_features')
    call_command('seed_e2e_features')  # second run changes nothing structural

    roles = dict(UserProfile.objects.filter(user__username__startswith='e2e_').values_list('user__username', 'role'))
    assert roles == {'e2e_admin': 'school_admin', 'e2e_counsellor': 'counsellor', 'e2e_clerk': 'clerk',
                     'e2e_accountant': 'accountant', 'e2e_nurse': 'nurse', 'e2e_owner': 'group_admin',
                     'e2e_viewer': 'group_admin'}
    assert User.objects.get(username='e2e_admin').check_password('Ci-Pass-123')
    assert User.objects.get(username='demo_parent').check_password('Ci-Pass-123')
    assert House.objects.filter(name__startswith='E2E ').count() == 3
    group = SchoolGroup.objects.get(slug='e2e-chain')
    assert group.organizations.filter(slug='demo-academy').exists()
    assert dict(GroupMembership.objects.filter(group=group).values_list('user__username', 'role')) == {
        'e2e_owner': 'owner', 'e2e_viewer': 'viewer'}
