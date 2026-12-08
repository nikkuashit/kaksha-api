"""Super-admin management, model constraints, audit trail, auth payloads."""
import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from accounts.models import UserProfile
from tenants.models import AuditLog, GroupMembership, Organization, SchoolGroup
from tests.groups.conftest import PASSWORD, client_for, seed_school

User = get_user_model()


@pytest.mark.django_db
class TestModels:
    def test_group_and_membership(self, g1, g1a, make_group_user):
        u = make_group_user(g1, 'owner')
        assert g1a.group == g1 and list(g1.organizations.all()) == [g1a]
        assert str(g1) == 'Chain One'
        with pytest.raises(IntegrityError), transaction.atomic():
            GroupMembership.objects.create(user=u, group=g1, role='viewer')
        with pytest.raises(IntegrityError), transaction.atomic():
            SchoolGroup.objects.create(name='dup', slug='chain-one')

    def test_group_delete_sets_null(self, g1, g1a):
        g1.delete()
        g1a.refresh_from_db()
        assert g1a.group_id is None

    def test_role_choice_and_organization_null(self, make_group_user):
        u = make_group_user(None)
        assert u.profile.role == 'group_admin' and u.profile.organization_id is None
        assert ('group_admin', 'School Group Administrator') in UserProfile.ROLE_CHOICES
        u.profile.full_clean()

    def test_migration_state_is_clean(self):
        from django.core.management import call_command
        call_command('makemigrations', '--check', '--dry-run')


@pytest.mark.django_db
class TestSuperAdminCrud:
    def test_crud(self, super_client):
        r = super_client.post('/tenants/groups/', {'name': 'Trust', 'slug': 'trust', 'contact_email': 't@x.com'},
                              format='json')
        assert r.status_code == 201, r.content
        gid = r.json()['id']
        assert super_client.get('/tenants/groups/').json()['count'] == 1
        assert super_client.patch(f'/tenants/groups/{gid}/', {'name': 'Trust 2'}, format='json').json()['name'] == 'Trust 2'
        assert super_client.post('/tenants/groups/', {'name': 'x', 'slug': 'trust'}, format='json').status_code == 400
        assert super_client.delete(f'/tenants/groups/{gid}/').status_code == 204

    def test_non_super_forbidden(self, make_client, org_a, g1):
        c = make_client(org_a, 'school_admin')
        assert c.get('/tenants/groups/').status_code == 403
        assert c.post(f'/tenants/groups/{g1.id}/attach/', {'organization': 'school-a'}, format='json').status_code == 403
        assert c.get(f'/tenants/groups/{g1.id}/members/').status_code == 403

    def test_delete_blocked_while_schools_attached(self, super_client, g1, g1a):
        assert super_client.delete(f'/tenants/groups/{g1.id}/').status_code == 400

    def test_attach_detach(self, super_client, g1, g2, solo):
        r = super_client.post(f'/tenants/groups/{g1.id}/attach/', {'organization': 'solo'}, format='json')
        assert r.status_code == 200 and r.json()['school_count'] == 1
        solo.refresh_from_db()
        assert solo.group_id == g1.id
        # at most one group
        r = super_client.post(f'/tenants/groups/{g2.id}/attach/', {'organization': 'solo'}, format='json')
        assert r.status_code == 400
        # detaching from the wrong group is refused
        assert super_client.post(f'/tenants/groups/{g2.id}/detach/', {'organization': 'solo'}, format='json').status_code == 400
        assert super_client.post(f'/tenants/groups/{g1.id}/detach/', {'organization': 'solo'}, format='json').status_code == 200
        solo.refresh_from_db()
        assert solo.group_id is None
        assert super_client.post(f'/tenants/groups/{g1.id}/attach/', {'organization': 'nope'}, format='json').status_code == 400

    def test_detach_revokes_owner_access(self, super_client, group_client, g1, g1a):
        owner = group_client(g1, 'owner', slug='g1a')
        assert owner.get('/academics/students/').status_code == 200
        super_client.post(f'/tenants/groups/{g1.id}/detach/', {'organization': 'g1a'}, format='json')
        assert owner.get('/academics/students/').status_code == 403

    def test_members_create_new_user_and_login(self, super_client, g1, g1a):
        r = super_client.post(f'/tenants/groups/{g1.id}/members/', {
            'role': 'owner', 'new_user': {'email': 'boss@chain.com', 'first_name': 'Big', 'last_name': 'Boss'}},
            format='json')
        assert r.status_code == 201, r.content
        cred = r.json()['credentials']
        assert r.json()['membership']['role'] == 'owner' and r.json()['membership']['must_change_password']
        user = User.objects.get(username=cred['username'])
        assert user.profile.role == 'group_admin' and user.profile.organization_id is None
        assert user.profile.must_change_password is True
        # login WITHOUT X-Org-Slug works and shows memberships
        login = APIClient().post('/auth/login/', {'username': cred['username'], 'password': cred['password']},
                                 format='json')
        assert login.status_code == 200, login.content
        u = login.json()['user']
        assert u['role'] == 'group_admin' and u['organization'] is None
        assert u['group_memberships'] == [{'group_id': str(g1.id), 'group_name': 'Chain One', 'role': 'owner'}]
        assert u['must_change_password'] is True
        # password never listed again
        assert cred['password'] not in str(super_client.get(f'/tenants/groups/{g1.id}/members/').json())

    def test_must_change_password_gate_for_group_admin(self, super_client, g1, g1a):
        r = super_client.post(f'/tenants/groups/{g1.id}/members/', {
            'role': 'viewer', 'new_user': {'email': 'v@chain.com'}}, format='json')
        cred = r.json()['credentials']
        user = User.objects.get(username=cred['username'])
        c = client_for(user)
        gate = c.get('/groups/mine/')
        assert gate.status_code == 403 and gate.json()['code'] == 'password_change_required'
        assert c.get('/auth/user/').status_code == 200

    def test_members_add_existing_update_remove(self, super_client, g1, g2, make_group_user):
        u = make_group_user(None, username='existing-ga')
        url = f'/tenants/groups/{g1.id}/members/'
        r = super_client.post(url, {'role': 'viewer', 'username': 'existing-ga'}, format='json')
        assert r.status_code == 201 and 'credentials' not in r.json()
        r = super_client.post(url, {'role': 'owner', 'username': 'existing-ga'}, format='json')
        assert r.status_code == 200 and r.json()['membership']['role'] == 'owner'
        assert GroupMembership.objects.filter(user=u).count() == 1
        # same user in a second group is fine
        assert super_client.post(f'/tenants/groups/{g2.id}/members/', {'role': 'viewer', 'username': 'existing-ga'},
                                 format='json').status_code == 201
        assert len(super_client.get(url).json()['results']) == 1
        assert super_client.delete(f'{url}?username=existing-ga').status_code == 204
        assert super_client.delete(f'{url}?username=existing-ga').status_code == 404
        assert super_client.delete(url).status_code == 400
        assert GroupMembership.objects.filter(user=u, group=g2).exists()

    def test_cannot_add_school_user_or_bad_payloads(self, super_client, g1, g1a, make_client):
        teacher = make_client(g1a, 'school_staff')
        url = f'/tenants/groups/{g1.id}/members/'
        assert super_client.post(url, {'role': 'owner', 'username': teacher.user.username},
                                 format='json').status_code == 400
        assert super_client.post(url, {'role': 'owner', 'username': 'ghost'}, format='json').status_code == 400
        assert super_client.post(url, {'role': 'boss', 'username': 'x'}, format='json').status_code == 400
        assert super_client.post(url, {'role': 'owner'}, format='json').status_code == 400
        both = {'role': 'owner', 'username': 'a', 'new_user': {'email': 'a@b.com'}}
        assert super_client.post(url, both, format='json').status_code == 400
        assert super_client.post(url, {'role': 'owner', 'new_user': {'email': teacher.user.email}},
                                 format='json').status_code == 400

    def test_roles_endpoint(self, super_client, make_client, org_a):
        ids = [r['id'] for r in super_client.get('/accounts/roles/').json()]
        assert 'group_admin' in ids
        sa = make_client(org_a, 'school_admin')
        assert 'group_admin' not in [r['id'] for r in sa.get('/accounts/roles/').json()]

    def test_school_admin_cannot_create_group_admin_user(self, make_client, org_a):
        sa = make_client(org_a, 'school_admin')
        r = sa.post('/accounts/users/', {'username': 'sneaky', 'password': 'Passw0rd!xyz', 'role': 'group_admin'},
                    format='json')
        assert r.status_code == 400


@pytest.mark.django_db
class TestAudit:
    def _rows(self, **kw):
        return AuditLog.objects.filter(**kw)

    def test_management_events_logged(self, super_client, g1, g2, solo, make_group_user):
        super_client.post(f'/tenants/groups/{g1.id}/attach/', {'organization': 'solo'}, format='json')
        super_client.post(f'/tenants/groups/{g1.id}/detach/', {'organization': 'solo'}, format='json')
        assert self._rows(action='group_attach', organization=solo).count() == 1
        assert self._rows(action='group_detach', organization=solo).count() == 1
        make_group_user(None, username='ga-x')
        super_client.post(f'/tenants/groups/{g1.id}/members/', {'role': 'viewer', 'username': 'ga-x'}, format='json')
        super_client.delete(f'/tenants/groups/{g1.id}/members/?username=ga-x')
        assert self._rows(action='group_member_add').count() == 1
        assert self._rows(action='group_member_remove').count() == 1
        row = self._rows(action='group_member_add').first()
        assert row.changes['extra']['username'] == 'ga-x' and row.changes['extra']['role'] == 'viewer'

    def test_school_creation_logged_on_new_school(self, group_client, g1):
        c = group_client(g1, 'owner')
        c.post(f'/groups/{g1.id}/schools/', {
            'name': 'N', 'slug': 'n-school', 'email': 'n@x.com', 'admin_email': 'a@n.com'}, format='json')
        org = Organization.objects.get(slug='n-school')
        row = self._rows(organization=org, model_name='tenants.Organization', action='create').first()
        assert row.user_id == c.user.profile.id
        assert row.changes['extra']['acted_by_group_admin'] == c.user.username
        assert row.changes['extra']['created_in_group'] == str(g1.id)

    def test_acting_owner_writes_show_in_school_audit_log(self, group_client, make_client, g1, g1a, g1b):
        _ay, _sec, studs = seed_school(g1a, 1)
        owner = group_client(g1, 'owner', slug='g1a')
        r = owner.patch(f'/academics/students/{studs[0].id}/', {'first_name': 'Renamed'}, format='json')
        assert r.status_code == 200, r.content
        rows = self._rows(organization=g1a, user=owner.user.profile)
        assert rows.exists()
        extra = rows.first().changes.get('extra') or {}
        assert extra['acted_by_group_admin'] == owner.user.username and extra['group_role'] == 'owner'
        assert not self._rows(organization=g1b, user=owner.user.profile).exists()
        # the school's own principal sees it in /tenants/audit-log/
        principal = make_client(g1a, 'school_admin')
        data = principal.get('/tenants/audit-log/?page_size=100').json()
        results = data['results'] if isinstance(data, dict) else data
        mine = [x for x in results if x['user_username'] == owner.user.username]
        assert mine and mine[0]['user_role'] == 'group_admin'
        # and the owner can read that school's log while acting there
        assert owner.get('/tenants/audit-log/').status_code == 200
        # the other school's principal does not
        other = make_client(g1b, 'school_admin')
        data = other.get('/tenants/audit-log/?page_size=100').json()
        results = data['results'] if isinstance(data, dict) else data
        assert not [x for x in results if x['user_username'] == owner.user.username]


@pytest.mark.django_db
class TestAuthPayload:
    def test_auth_user_payload(self, group_client, g1, g2, g1a, make_group_user):
        u = make_group_user(g1, 'viewer')
        GroupMembership.objects.create(user=u, group=g2, role='owner')
        GroupMembership.objects.create(user=u, group=SchoolGroup.objects.create(name='Old', slug='old'),
                                       role='owner', is_active=False)
        data = client_for(u).get('/auth/user/').json()
        assert data['role'] == 'group_admin' and data['organization'] is None
        assert data['group_memberships'] == [
            {'group_id': str(g1.id), 'group_name': 'Chain One', 'role': 'viewer'},
            {'group_id': str(g2.id), 'group_name': 'Chain Two', 'role': 'owner'}]

    def test_auth_user_with_slug_of_member_school(self, group_client, g1, g1a):
        c = group_client(g1, 'owner', slug='g1a')
        assert c.get('/auth/user/').status_code == 200

    def test_auth_user_ignores_stale_slug(self, group_client, g1, g2a):
        c = group_client(g1, 'owner', slug='g2a')
        assert c.get('/auth/user/').status_code == 200  # group-level path: slug is irrelevant
        assert c.get('/groups/mine/').status_code == 200

    def test_login_without_slug_and_group_admin_login(self, make_group_user, g1):
        u = make_group_user(g1, 'owner', username='owner-login')
        r = APIClient().post('/auth/login/', {'username': 'owner-login', 'password': PASSWORD}, format='json')
        assert r.status_code == 200, r.content
        assert r.json()['user']['group_memberships'][0]['role'] == 'owner'
        # login with a slug header of a school outside the group also succeeds (login is pre-school)
        r = APIClient().post('/auth/login/', {'username': 'owner-login', 'password': PASSWORD}, format='json',
                             HTTP_X_ORG_SLUG='anything')
        assert r.status_code == 200
        # the login audit row exists and is not attached to a school
        assert AuditLog.objects.filter(action='login', user=u.profile).exists()

    def test_other_users_get_empty_memberships(self, make_client, org_a):
        c = make_client(org_a, 'school_admin')
        assert c.get('/auth/user/').json()['group_memberships'] == []

    def test_my_organization_group_field(self, make_client, g1a, solo):
        a = make_client(g1a, 'school_admin').get('/tenants/my-organization/').json()
        assert a['group']['name'] == 'Chain One' and 'acting_as_group_admin' not in a
        b = make_client(solo, 'school_admin').get('/tenants/my-organization/').json()
        assert b['group'] is None


@pytest.mark.django_db
class TestCrossGroupIsolation:
    """An owner of group A reaches nothing of group B or of ungrouped schools, anywhere."""

    URLS = ['/academics/students/', '/fees/student-fees/', '/tenants/my-organization/', '/hr/employees/',
            '/accounts/users/', '/tenants/audit-log/', '/reports/dashboard/admin_dashboard/']

    def test_no_access_via_any_slug(self, group_client, g1, g1a, g2a, solo):
        seed_school(g2a, 3)
        seed_school(solo, 3)
        for slug in ('g2a', 'solo'):
            c = group_client(g1, 'owner', slug=slug)
            for url in self.URLS:
                assert c.get(url).status_code == 403, (slug, url)
            assert c.post('/academics/grade-types/', {'number': 1, 'name': 'x'}, format='json').status_code == 403

    def test_group_endpoints_isolated(self, group_client, g1, g2, g1a, g2a, solo):
        seed_school(g2a, 3)
        seed_school(solo, 3)
        c = group_client(g1, 'owner')
        for url in (f'/groups/{g2.id}/dashboard/', f'/groups/{g2.id}/billing/', f'/groups/{g2.id}/reports/fees/',
                    f'/groups/{g2.id}/reports/students/?format=csv'):
            assert c.get(url).status_code == 404, url
        assert c.post(f'/groups/{g2.id}/schools/', {'name': 'x'}, format='json').status_code == 404
        mine = c.get('/groups/mine/').json()['groups']
        assert [g['slug'] for g in mine] == ['chain-one']
        assert 'g2a' not in str(mine) and 'solo' not in str(mine)

    def test_user_list_limited_to_acting_school(self, group_client, make_client, g1, g1a, g1b):
        make_client(g1a, 'school_staff')
        make_client(g1b, 'school_staff')
        c = group_client(g1, 'owner', slug='g1a')
        users = c.get('/accounts/users/').json()
        users = users['results'] if isinstance(users, dict) else users
        assert len(users) == 1 and users[0]['role'] == 'school_staff'
