"""Additive fields for the web bug-fix pass: Organization.group, SchoolGroup.member_count."""
import pytest

from tenants.models import GroupMembership

pytestmark = pytest.mark.django_db


def rows(r):
    d = r.json()
    return d['results'] if isinstance(d, dict) and 'results' in d else d


def test_organization_list_exposes_group(super_client, g1, g1a, solo):
    """H14a: the web attach list needs `group` to hide schools that already belong to a chain."""
    data = {o['slug']: o for o in rows(super_client.get('/tenants/organizations/'))}
    assert data['g1a']['group'] == str(g1.id)
    assert data['g1a']['group_name'] == 'Chain One'
    assert data['solo']['group_name'] is None
    assert data['solo']['group'] is None


def test_organization_group_is_read_only(super_client, g1, g2, g1a):
    r = super_client.patch(f'/tenants/organizations/{g1a.id}/', {'group': str(g2.id)}, format='json')
    assert r.status_code in (200, 400)
    g1a.refresh_from_db()
    assert g1a.group_id == g1.id


def test_group_list_exposes_member_count(super_client, g1, make_group_user):
    make_group_user(g1, 'owner')
    make_group_user(g1, 'viewer')
    make_group_user(None)  # not a member
    row = next(g for g in rows(super_client.get('/tenants/groups/')) if g['id'] == str(g1.id))
    assert row['member_count'] == 2
    assert GroupMembership.objects.filter(group=g1).count() == 2
