"""Company console foundation: platform staff are separate from school users and see only what their role allows."""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from platform_ops import capabilities as caps
from platform_ops.models import PlatformMember
from tenants.models import AuditLog

pytestmark = pytest.mark.django_db
User = get_user_model()
ME, TEAM = '/platform/me/', '/platform/team/'
ROLES = ('sales', 'accounts', 'support', 'analyst')


def bearer(user, org=None):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}',
                  **({'HTTP_X_ORG_SLUG': org.slug} if org else {}))
    return c


def make_member(role, name=None, must_change=False):
    name = name or f'{role}-user'
    user = User.objects.create_user(name, f'{name}@kaksha.test', 'Start@12345', first_name=name.title())
    PlatformMember.objects.create(user=user, role=role, must_change_password=must_change)
    return user


@pytest.fixture
def owner():
    return User.objects.create_superuser('boss', 'boss@kaksha.test', 'Boss@12345')


def new_member_payload(**kw):
    data = {'username': 'riya.sales', 'email': 'riya@kaksha.test', 'first_name': 'Riya', 'last_name': 'Shah', 'role': 'sales'}
    data.update(kw)
    return data


# ------------------------------------------------------------------ capabilities


def test_roles_have_distinct_capabilities_and_only_the_owner_has_everything():
    assert caps.can.__name__ == 'can'
    assert caps.EVERYTHING in caps.capabilities_for('owner')
    for role in ROLES:
        assert caps.EVERYTHING not in caps.capabilities_for(role)
        assert 'me.read' in caps.capabilities_for(role)
        assert 'team.write' not in caps.capabilities_for(role)          # only the owner manages the team
    assert 'invoices.write' in caps.capabilities_for('accounts') and 'invoices.write' not in caps.capabilities_for('sales')
    assert 'leads.write' in caps.capabilities_for('sales') and 'leads.write' not in caps.capabilities_for('support')
    assert 'tickets.write' in caps.capabilities_for('support') and 'tickets.write' not in caps.capabilities_for('accounts')
    assert not [c for c in caps.capabilities_for('analyst') if c.endswith('.write')]
    assert caps.capabilities_for('nobody') == ()


def test_nobody_gets_student_or_parent_data_capabilities():
    for role in ROLES:
        assert not [c for c in caps.capabilities_for(role) if c.split('.')[0] in ('students', 'parents', 'marks', 'health')]


def test_platform_role_of_each_kind_of_user(owner, org_a, make_client):
    assert caps.platform_role(owner) == 'owner'
    assert caps.platform_role(make_member('support')) == 'support'
    assert caps.platform_role(make_client(org_a, 'school_admin').user) is None
    assert caps.platform_role(make_client(org_a, 'super_admin').user) == 'owner'
    ghost = make_member('sales', 'ghost')
    PlatformMember.objects.filter(user=ghost).update(is_active=False)
    assert caps.platform_role(User.objects.get(pk=ghost.pk)) is None


# ------------------------------------------------------------------ who am I


def test_me_for_owner_and_for_each_role(owner):
    r = bearer(owner).get(ME).json()
    assert r['role'] == 'owner' and r['everything'] is True and r['role_label'] == 'Owner'
    for role in ROLES:
        body = bearer(make_member(role)).get(ME).json()
        assert body['role'] == role and body['everything'] is False and 'me.read' in body['capabilities']
        assert body['capabilities'] == list(caps.capabilities_for(role))


def test_school_users_and_strangers_cannot_open_the_console(org_a, make_client, anon_client):
    for role in ('school_admin', 'school_staff', 'parent', 'student', 'accountant', 'clerk'):
        c = make_client(org_a, role)
        assert c.get(ME).status_code == 403, role
        assert c.get(TEAM).status_code == 403, role
    assert anon_client.get(ME).status_code in (401, 403)


# ------------------------------------------------------------------ the team


def test_only_the_owner_can_list_or_change_the_team(owner):
    member = make_member('support')
    for role in ROLES:
        c = bearer(make_member(role, f'{role}-x'))
        assert c.get(TEAM).status_code == 403, role
        assert c.post(TEAM, new_member_payload(), format='json').status_code == 403
        assert c.patch(f'{TEAM}{member.platform_member.id}/', {'role': 'sales'}, format='json').status_code == 403
        assert c.post(f'{TEAM}{member.platform_member.id}/reset-password/').status_code == 403
    r = bearer(owner).get(TEAM).json()
    assert [row['username'] for row in r['results'] if row['is_owner']] == ['boss']
    assert {x['key'] for x in r['assignable_roles']} == set(ROLES)
    assert 'temporary_password' not in str(r)


def test_owner_creates_a_member_who_signs_in_and_must_change_the_password(owner):
    r = bearer(owner).post(TEAM, new_member_payload(), format='json')
    assert r.status_code == 201
    body = r.json()
    pw = body['temporary_password']
    assert len(pw) == 16 and body['role'] == 'sales' and body['must_change_password'] is True
    assert PlatformMember.objects.get(user__username='riya.sales').created_by == owner
    # sign in with it
    login = APIClient().post('/auth/login/', {'username': 'riya.sales', 'password': pw}, format='json')
    assert login.status_code == 200, login.content
    u = login.json()['user']
    assert u['role'] == 'platform_staff' and u['platform_role'] == 'sales' and u['must_change_password'] is True
    # the listing never shows it again
    assert 'temporary_password' not in str(bearer(owner).get(TEAM).json())


def test_a_new_member_is_stuck_on_the_password_change_until_it_is_done(owner):
    pw = bearer(owner).post(TEAM, new_member_payload(), format='json').json()['temporary_password']
    c = bearer(User.objects.get(username='riya.sales'))
    assert c.get(ME).status_code == 200 and c.get(ME).json()['must_change_password'] is True
    blocked = c.get('/platform/team/')
    assert blocked.status_code == 403 and blocked.json()['code'] == 'password_change_required'
    done = c.post('/accounts/users/change-password/', {'new_password': 'My-New-Pass#2026'}, format='json')
    assert done.status_code == 200, done.content
    assert c.get(ME).json()['must_change_password'] is False
    assert APIClient().post('/auth/login/', {'username': 'riya.sales', 'password': pw}, format='json').status_code == 400
    assert APIClient().post('/auth/login/', {'username': 'riya.sales', 'password': 'My-New-Pass#2026'}, format='json').status_code == 200


@pytest.mark.parametrize('change,field', [
    ({'username': 'ab'}, 'username'), ({'username': 'has space'}, 'username'), ({'username': 'boss'}, 'username'),
    ({'email': 'nope'}, 'email'), ({'email': 'boss@kaksha.test'}, 'email'), ({'first_name': ' '}, 'first_name'),
    ({'role': 'owner'}, 'role'), ({'role': 'school_admin'}, 'role'), ({'role': ''}, 'role'),
])
def test_creating_a_member_is_validated(owner, change, field):
    r = bearer(owner).post(TEAM, new_member_payload(**change), format='json')
    assert r.status_code == 400 and field in r.json()
    assert PlatformMember.objects.count() == 0


def test_a_school_users_email_cannot_be_reused_for_staff(owner, org_a, make_client):
    school = make_client(org_a, 'school_admin')
    r = bearer(owner).post(TEAM, new_member_payload(email=school.user.email, username='other.name'), format='json')
    assert r.status_code == 400 and 'email' in r.json()


def test_owner_changes_a_role_and_deactivates_and_reactivates(owner):
    m = make_member('sales', 'sam').platform_member
    c = bearer(owner)
    assert c.patch(f'{TEAM}{m.id}/', {'role': 'accounts'}, format='json').json()['role'] == 'accounts'
    assert c.patch(f'{TEAM}{m.id}/', {'role': 'owner'}, format='json').status_code == 400
    assert c.patch(f'{TEAM}{m.id}/', {'role': 'wizard'}, format='json').status_code == 400
    old_token = bearer(User.objects.get(username='sam'))
    assert old_token.get(ME).status_code == 200
    assert c.patch(f'{TEAM}{m.id}/', {'is_active': False}, format='json').json()['is_active'] is False
    assert old_token.get(ME).status_code in (401, 403)                             # the existing session stops too
    assert APIClient().post('/auth/login/', {'username': 'sam', 'password': 'Start@12345'}, format='json').status_code == 400
    c.patch(f'{TEAM}{m.id}/', {'is_active': True}, format='json')
    assert APIClient().post('/auth/login/', {'username': 'sam', 'password': 'Start@12345'}, format='json').status_code == 200
    assert c.patch(f'{TEAM}00000000-0000-0000-0000-000000000000/', {'role': 'sales'}, format='json').status_code == 404


def test_reset_password_gives_a_new_temporary_one(owner):
    user = make_member('support', 'sue')
    r = bearer(owner).post(f'{TEAM}{user.platform_member.id}/reset-password/')
    assert r.status_code == 200 and r.json()['must_change_password'] is True
    new = r.json()['temporary_password']
    assert APIClient().post('/auth/login/', {'username': 'sue', 'password': 'Start@12345'}, format='json').status_code == 400
    assert APIClient().post('/auth/login/', {'username': 'sue', 'password': new}, format='json').status_code == 200


# ------------------------------------------------------------------ the wall around school data


@pytest.mark.parametrize('path', [
    '/academics/students/', '/academics/sections/', '/fees/payments/', '/accounts/users/', '/tenants/schools/',
    '/tenants/organizations/', '/groups/mine/', '/notifications/hub/templates/', '/tenants/audit-log/',
    '/health-records/', '/hr/employees/', '/transport/routes/',
])
def test_platform_staff_cannot_reach_school_endpoints_even_when_naming_a_school(org_a, path):
    for role in ROLES:
        c = bearer(make_member(role, f'{role}-wall'), org_a)
        r = c.get(path)
        assert r.status_code in (403, 404), (role, path, r.status_code)
        if r.status_code == 403 and path != '/notifications/hub/templates/':
            assert r.json().get('code') == 'platform_staff_only', (role, path, r.json())


def test_platform_staff_cannot_write_to_school_endpoints(org_a):
    c = bearer(make_member('support'), org_a)
    assert c.post('/academics/students/', {}, format='json').status_code == 403
    assert c.patch('/tenants/branding/', {}, format='json').status_code in (403, 405)


def test_a_company_member_is_not_a_group_admin_or_super_admin(owner):
    user = make_member('accounts')
    from accounts.permissions import get_role
    assert get_role(user) is None


# ------------------------------------------------------------------ the owner

def test_the_owner_still_has_the_school_screens_and_the_console(owner, org_a):
    c = bearer(owner, org_a)
    assert c.get(ME).status_code == 200 and c.get(TEAM).status_code == 200
    assert c.get('/tenants/organizations/').status_code == 200


def test_team_changes_are_audited_with_who_did_them(owner):
    c = bearer(owner)
    c.post(TEAM, new_member_payload(), format='json')
    member = PlatformMember.objects.get(user__username='riya.sales')
    c.patch(f'{TEAM}{member.id}/', {'role': 'accounts'}, format='json')
    rows = AuditLog.objects.filter(model_name='platform_ops.PlatformMember').order_by('created_at')
    assert rows.count() == 2
    first = rows.first()
    assert first.changes['extra']['platform_user'] == 'boss' and first.changes['extra']['platform_role'] == 'owner'
    assert 'temporary_password' not in str(first.changes) and 'Start@' not in str(first.changes)
