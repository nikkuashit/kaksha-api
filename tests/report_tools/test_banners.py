from datetime import timedelta

import pytest
from django.utils import timezone

from report_tools.models import SystemBanner

MANAGE = '/report-tools/banners/'
ACTIVE = '/report-tools/banners-active/'


def mk(org=None, **kw):
    kw.setdefault('message', 'Hello')
    return SystemBanner.objects.create(organization=org, **kw)


def msgs(client):
    return {b['message'] for b in client.get(ACTIVE).data['results']}


def test_school_admin_manages_own_school_only(org_a, org_b, make_client):
    a = make_client(org_a, 'school_admin')
    r = a.post(MANAGE, {'message': 'Holiday', 'level': 'warning', 'audience_roles': ['parent']}, format='json')
    assert r.status_code == 201 and r.data['scope'] == 'school'
    foreign = mk(org_b, message='B only')
    assert a.get(f'{MANAGE}{foreign.id}/').status_code == 404
    assert a.patch(f'{MANAGE}{foreign.id}/', {'message': 'x'}, format='json').status_code == 404
    assert a.delete(f'{MANAGE}{foreign.id}/').status_code == 404
    # cannot create a platform banner
    p = a.post(MANAGE, {'message': 'All', 'scope': 'platform'}, format='json')
    assert p.status_code == 201 and p.data['scope'] == 'school'
    assert a.delete(f"{MANAGE}{r.data['id']}/").status_code == 204


def test_other_roles_cannot_manage(org_a, make_client):
    for role in ('school_staff', 'parent', 'student'):
        c = make_client(org_a, role)
        assert c.post(MANAGE, {'message': 'x'}, format='json').status_code == 403
        assert c.get(MANAGE).status_code == 403


def test_super_admin_platform_banner_shows_everywhere(org_a, org_b, make_client):
    sa = make_client(org_a, 'super_admin')
    r = sa.post(MANAGE, {'message': 'Maintenance tonight', 'level': 'critical', 'scope': 'platform'}, format='json')
    assert r.status_code == 201 and r.data['scope'] == 'platform'
    assert 'Maintenance tonight' in msgs(make_client(org_a, 'parent'))
    assert 'Maintenance tonight' in msgs(make_client(org_b, 'school_staff'))
    # school admins do not see (or edit) platform banners in the manage list
    assert make_client(org_b, 'school_admin').get(MANAGE).data == []


def test_active_filters_window_flag_audience_and_school(org_a, org_b, make_client):
    now = timezone.now()
    mk(org_a, message='live')
    mk(org_a, message='off', is_active=False)
    mk(org_a, message='future', starts_at=now + timedelta(hours=1))
    mk(org_a, message='expired', ends_at=now - timedelta(hours=1))
    mk(org_a, message='parents', audience_roles=['parent'])
    mk(org_b, message='other school')
    assert msgs(make_client(org_a, 'school_staff')) == {'live'}
    assert msgs(make_client(org_a, 'parent')) == {'live', 'parents'}
    assert msgs(make_client(org_b, 'parent')) == {'other school'}
    # header cannot be used to read another school's banners
    assert make_client(org_a, 'parent', header_org=org_b).get(ACTIVE).status_code == 403


def test_critical_not_dismissible_and_sorted_first(org_a, make_client):
    mk(org_a, message='fyi', level='info')
    mk(org_a, message='down', level='critical')
    res = make_client(org_a, 'student').get(ACTIVE).data['results']
    assert [b['message'] for b in res] == ['down', 'fyi']
    assert [b['dismissible'] for b in res] == [False, True]


def test_validation(org_a, make_client):
    a = make_client(org_a, 'school_admin')
    now = timezone.now()
    bad = a.post(MANAGE, {'message': 'x', 'starts_at': now.isoformat(),
                          'ends_at': (now - timedelta(days=1)).isoformat()}, format='json')
    assert bad.status_code == 400
    assert a.post(MANAGE, {'message': 'x', 'audience_roles': ['hacker']}, format='json').status_code == 400
    assert a.post(MANAGE, {'message': 'x', 'level': 'nuclear'}, format='json').status_code == 400


def test_active_requires_login(anon_client):
    assert anon_client.get(ACTIVE).status_code in (401, 403)
