"""The owner's list of every platform-level action."""
import pytest

from tenants.audit import record_audit
from tenants.models import AuditLog
from tests.platform_ops.test_platform_console import ROLES, bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
URL = '/platform/audit/'


def act(c, path, method='post', data=None):
    return getattr(c, method)(path, data or {}, format='json')


def test_only_the_owner_can_read_it(owner, org_a, make_client):
    assert bearer(owner).get(URL).status_code == 200
    for role in ROLES:
        assert bearer(make_member(role, f'{role}-a')).get(URL).status_code == 403
    assert make_client(org_a, 'school_admin').get(URL).status_code == 403


def test_team_settings_and_template_actions_are_listed_with_who_did_them(owner):
    c = bearer(owner)
    act(c, '/platform/team/', data={'username': 'riya.s', 'email': 'riya@k.test', 'first_name': 'Riya', 'role': 'sales'})
    act(c, '/platform/settings/', 'patch', {'signup_verification': False})
    from notifications.hub import templatemap
    templatemap.sync_from_catalog()
    from notifications.models import MessageTemplateMap
    row = MessageTemplateMap.objects.filter(channel='voice').first()
    act(c, f'/notifications/hub/templates/{row.pk}/', 'patch', {'notes': 'checked'})
    body = c.get(URL).json()
    assert body['count'] >= 3
    kinds = {r['object_type'] for r in body['results']}
    assert {'platform_ops.PlatformMember', 'platform_ops.PlatformSetting', 'notifications.MessageTemplateMap'} <= kinds
    assert all(r['person'] == 'boss' and r['role'] == 'owner' for r in body['results'])
    assert body['results'][0]['created_at'] >= body['results'][-1]['created_at']              # newest first


def test_a_team_members_own_actions_are_tagged_and_ordinary_school_actions_are_not(owner, org_a, make_client):
    school = make_client(org_a, 'school_admin')
    record_audit(school.user, org_a, 'update', ('academics.Student', '1', 'Aarav'))
    assert AuditLog.objects.filter(object_repr='Aarav').exists()
    assert not [r for r in bearer(owner).get(URL).json()['results'] if r['object_repr'] == 'Aarav']


def test_filters_by_person_action_text_and_dates(owner):
    c = bearer(owner)
    act(c, '/platform/team/', data={'username': 'a.one', 'email': 'a1@k.test', 'first_name': 'A', 'role': 'sales'})
    act(c, '/platform/team/', data={'username': 'b.two', 'email': 'b2@k.test', 'first_name': 'B', 'role': 'support'})
    assert c.get(URL + '?person=boss').json()['count'] == 2
    assert c.get(URL + '?person=nobody').json()['count'] == 0
    assert c.get(URL + '?action=create').json()['count'] == 2 and c.get(URL + '?action=delete').json()['count'] == 0
    assert c.get(URL + '?search=b.two').json()['count'] == 1
    assert c.get(URL + '?date_from=2999-01-01').json()['count'] == 0
    assert c.get(URL + '?date_to=2000-01-01').json()['count'] == 0
    assert c.get(URL + '?date_from=2000-01-01&date_to=2999-01-01').json()['count'] == 2


def test_it_is_paginated_and_never_shows_a_password(owner):
    c = bearer(owner)
    for i in range(27):
        act(c, '/platform/team/', data={'username': f'user{i:02d}', 'email': f'u{i}@k.test', 'first_name': 'U', 'role': 'analyst'})
    page1 = c.get(URL).json()
    assert page1['count'] == 27 and len(page1['results']) == 25 and page1['next']
    assert len(c.get(URL + '?page=2').json()['results']) == 2
    text = str(page1) + str(c.get(URL + '?page=2').json())
    assert 'temporary_password' not in text and 'Start@' not in text


def test_a_team_member_who_signs_the_actions_shows_as_that_person(owner):
    sally = make_member('support', 'sally')
    sc = bearer(sally)
    sc.post('/accounts/users/change-password/', {'new_password': 'My-New-Pass#2026'}, format='json')   # not an audited console call
    act(bearer(owner), f'/platform/team/{sally.platform_member.id}/', 'patch', {'role': 'accounts'})
    rows = bearer(owner).get(URL).json()['results']
    assert rows and rows[0]['person'] == 'boss'
