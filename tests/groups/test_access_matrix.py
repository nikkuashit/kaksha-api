"""Role + middleware matrix for group_admin users."""
import pytest

from accounts.permissions import get_role
from tenants.models import GroupMembership

SCHOOL_GET = '/academics/students/'
SCHOOL_WRITE = '/academics/grade-types/'


def _post(client):
    return client.post(SCHOOL_WRITE, {'number': 3, 'name': 'Class 3', 'short_name': '3', 'category': 'primary'},
                       format='json')


@pytest.mark.django_db
class TestOwner:
    def test_owner_reads_and_writes_in_member_schools(self, group_client, g1, g1a, g1b):
        for org in (g1a, g1b):
            c = group_client(g1, 'owner', slug=org.slug)
            assert c.get(SCHOOL_GET).status_code == 200
            r = _post(c)
            assert r.status_code == 201, r.content
        from academics.models import GradeType
        assert GradeType.all_objects.filter(organization=g1a).count() == 1
        assert GradeType.all_objects.filter(organization=g1b).count() == 1

    def test_effective_role_is_school_admin_only_in_request(self, group_client, g1, g1a, make_group_user):
        user = make_group_user(g1, 'owner')
        assert get_role(user) == 'group_admin'  # outside a request
        c = group_client(g1, 'owner', slug=g1a.slug)
        me = c.get('/tenants/my-organization/')
        assert me.status_code == 200
        assert me.data['organization']['slug'] == 'g1a'
        assert me.data['acting_as_group_admin'] is True
        assert me.data['group']['slug'] == 'chain-one'

    def test_owner_scoped_to_slug_school_data(self, group_client, g1, g1a, g1b):
        from tests.groups.conftest import seed_school
        seed_school(g1a, 2)
        seed_school(g1b, 5)
        c = group_client(g1, 'owner', slug=g1a.slug)
        data = c.get('/academics/students/?page_size=100').data
        rows = data['results'] if isinstance(data, dict) else data
        assert len(rows) == 2


@pytest.mark.django_db
class TestDenied:
    def test_no_slug_403_on_school_endpoints(self, group_client, g1, g1a):
        c = group_client(g1, 'owner')
        assert c.get(SCHOOL_GET).status_code == 403
        assert c.get('/tenants/my-organization/').status_code == 403

    def test_slug_outside_group(self, group_client, g1, g2a, solo, g1a):
        c = group_client(g1, 'owner', slug=g2a.slug)
        assert c.get(SCHOOL_GET).status_code == 403
        c2 = group_client(g1, 'owner', slug=solo.slug)
        assert c2.get(SCHOOL_GET).status_code == 403
        assert _post(c2).status_code == 403

    def test_unknown_slug_404(self, group_client, g1, g1a):
        c = group_client(g1, 'owner', slug='nope')
        r = c.get(SCHOOL_GET)
        assert r.status_code == 404 and r.json()['code'] == 'unknown_organization'

    def test_other_group_owner(self, group_client, g2, g1a):
        c = group_client(g2, 'owner', slug=g1a.slug)
        assert c.get(SCHOOL_GET).status_code == 403

    def test_inactive_membership(self, group_client, g1, g1a):
        c = group_client(g1, 'owner', slug=g1a.slug, is_active=False)
        assert c.get(SCHOOL_GET).status_code == 403

    def test_inactive_group(self, group_client, g1, g1a):
        c = group_client(g1, 'owner', slug=g1a.slug)
        g1.is_active = False
        g1.save()
        assert c.get(SCHOOL_GET).status_code == 403
        assert c.get('/groups/mine/').json()['groups'] == []

    def test_group_admin_without_membership(self, make_group_user, g1a):
        from tests.groups.conftest import client_for
        c = client_for(make_group_user(None), g1a.slug)
        assert c.get(SCHOOL_GET).status_code == 403

    def test_inactive_school_unknown(self, group_client, g1, g1a):
        g1a.is_active = False
        g1a.save()
        c = group_client(g1, 'owner', slug=g1a.slug)
        assert c.get(SCHOOL_GET).status_code == 404

    def test_school_users_cannot_use_group_endpoints(self, make_client, g1, g1a):
        c = make_client(g1a, 'school_admin')
        assert c.get('/groups/mine/').status_code == 403
        assert c.get(f'/groups/{g1.id}/dashboard/').status_code == 403
        assert c.post(f'/groups/{g1.id}/schools/', {}, format='json').status_code == 403

    def test_school_admin_cannot_use_slug_of_group_sibling(self, make_client, g1a, g1b):
        c = make_client(g1a, 'school_admin', header_org=g1b)
        assert c.get(SCHOOL_GET).status_code == 403

    def test_group_admin_cannot_manage_groups(self, group_client, g1, g1a):
        c = group_client(g1, 'owner')
        assert c.get('/tenants/groups/').status_code == 403
        assert c.post('/tenants/groups/', {'name': 'x', 'slug': 'x'}, format='json').status_code == 403
        assert c.get('/tenants/organizations/').status_code == 403


@pytest.mark.django_db
class TestSuperAdmin:
    def test_super_admin_unchanged(self, make_client, org_a, g1a):
        c = make_client(org_a, 'super_admin', header_org=g1a)
        assert c.get(SCHOOL_GET).status_code == 200
        assert c.get('/tenants/my-organization/').data['group']['slug'] == 'chain-one'
        assert 'acting_as_group_admin' not in c.get('/tenants/my-organization/').data

    def test_super_admin_group_endpoints_ignore_slug(self, make_client, org_a, g1, g1a):
        c = make_client(org_a, 'super_admin', header_org=org_a)
        assert c.get(f'/groups/{g1.id}/dashboard/').status_code == 200
        assert c.get('/groups/mine/').status_code == 200


@pytest.mark.django_db
class TestViewer:
    def test_viewer_reads(self, group_client, g1, g1a):
        c = group_client(g1, 'viewer', slug=g1a.slug)
        assert c.get(SCHOOL_GET).status_code == 200
        assert c.get('/tenants/my-organization/').data['group_role'] == 'viewer'

    @pytest.mark.parametrize('method', ['post', 'put', 'patch', 'delete'])
    def test_viewer_writes_blocked(self, group_client, g1, g1a, method):
        c = group_client(g1, 'viewer', slug=g1a.slug)
        r = getattr(c, method)(SCHOOL_WRITE, {'number': 3, 'name': 'x'}, format='json')
        assert r.status_code == 403
        assert r.json()['code'] == 'group_viewer_read_only'

    def test_viewer_write_blocked_everywhere(self, group_client, g1, g1a):
        c = group_client(g1, 'viewer', slug=g1a.slug)
        for url in ('/fees/payments/', '/accounts/users/', '/academics/students/'):
            assert c.post(url, {}, format='json').status_code == 403

    def test_viewer_cannot_read_medical_or_counselling(self, group_client, g1, g1a):
        from tests.groups.conftest import seed_school
        _ay, _sec, students = seed_school(g1a, 1)
        c = group_client(g1, 'viewer', slug=g1a.slug)
        sid = students[0].id
        assert c.get(f'/health/students/{sid}/record/').status_code == 403
        assert c.get('/health/overview/').status_code == 403
        assert c.get('/conduct/entries/').status_code == 403
        assert c.get('/conduct/summary/').status_code == 403
        owner = group_client(g1, 'owner', slug=g1a.slug)
        assert owner.get('/conduct/entries/').status_code == 200
        assert owner.get('/health/overview/').status_code == 200

    def test_viewer_student_blood_group_hidden(self, group_client, g1, g1a):
        from tests.groups.conftest import seed_school
        _ay, _sec, students = seed_school(g1a, 1)
        students[0].blood_group = 'O+'
        students[0].save()
        owner = group_client(g1, 'owner', slug=g1a.slug)
        viewer = group_client(g1, 'viewer', slug=g1a.slug)
        o = owner.get(f'/academics/students/{students[0].id}/')
        v = viewer.get(f'/academics/students/{students[0].id}/')
        assert o.status_code == v.status_code == 200
        assert o.data.get('blood_group') == 'O+'
        assert 'blood_group' not in v.data

    def test_viewer_private_notes_helper(self, group_client, g1, g1a):
        from accounts.permissions import can_see_private_behaviour_notes, can_see_medical_fields
        from tenants.context import GroupAccess, set_group_access, reset_group_access
        c = group_client(g1, 'viewer')
        token = set_group_access(GroupAccess(c.user.pk, g1a.id, g1.id, 'viewer'))
        try:
            assert get_role(c.user) == 'school_admin'
            assert can_see_private_behaviour_notes(c.user) is False
            assert can_see_medical_fields(c.user) is False
        finally:
            reset_group_access(token)

    def test_viewer_can_change_own_password(self, group_client, g1, g1a):
        c = group_client(g1, 'viewer', slug=g1a.slug)
        r = c.post('/accounts/users/change-password/', {'old_password': 'x', 'new_password': 'y'}, format='json')
        assert r.status_code == 400  # reached the view (wrong old password), not blocked by the viewer rule


@pytest.mark.django_db
def test_context_does_not_leak_between_requests(group_client, g1, g1a, make_client):
    owner = group_client(g1, 'owner', slug=g1a.slug)
    assert owner.get(SCHOOL_GET).status_code == 200
    from tenants.context import get_group_access
    assert get_group_access() is None
    # a group_admin's token on the wrong slug is still denied afterwards
    owner2 = group_client(g1, 'owner', slug='solo')
    assert owner2.get(SCHOOL_GET).status_code in (403, 404)
