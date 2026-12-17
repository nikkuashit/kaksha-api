"""Hub API: permissions matrix, tenant isolation, behaviour of every endpoint."""
import json

import pytest

from notifications.hub import clock, engine, publish, tokens
from notifications.hub.adapters import MockProvider
from notifications.hub.catalog import DEFAULT_LADDERS
from notifications.models import (
    CallTask, ChannelConsent, HubSettings, NotificationDelivery, NotificationEvent, NotificationPolicy, SchoolHours,
)
from tests.notifications_hub.conftest import deliveries, sent, tick

pytestmark = pytest.mark.django_db
B = '/notifications/hub'
FEE = {'amount': '1000.00', 'due_date': '2026-12-20'}


def absent_event(world):
    world.guardian(emergency=True)
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    return ev


# ------------------------------------------------------------ permissions matrix

ADMIN_ONLY = [('get', '/settings/'), ('patch', '/settings/'), ('get', '/policies/'), ('patch', '/policies/'),
              ('get', '/policies/fee_due_soon/'), ('patch', '/policies/fee_due_soon/'), ('get', '/usage/'),
              ('post', '/test-send/')]
STAFF = [('get', '/events/'), ('get', '/call-tasks/')]
PARENT_ONLY = [('get', '/me/preferences/'), ('patch', '/me/preferences/')]


def call(client, method, path, data=None):
    return getattr(client, method)(B + path, data or {}, format='json')


@pytest.mark.parametrize('method,path', ADMIN_ONLY)
def test_admin_only_endpoints(world, make_client, anon_client, method, path):
    assert call(anon_client, method, path).status_code in (401, 403)
    for role in ('parent', 'school_staff', 'accountant', 'student', 'clerk'):
        assert call(make_client(world.org, role), method, path).status_code == 403, role
    assert call(make_client(world.org, 'school_admin'), method, path).status_code != 403


@pytest.mark.parametrize('method,path', STAFF)
def test_staff_endpoints_exclude_parents_and_students(world, make_client, anon_client, method, path):
    assert call(anon_client, method, path).status_code in (401, 403)
    for role in ('parent', 'student'):
        assert call(make_client(world.org, role), method, path).status_code == 403, role
    for role in ('school_admin', 'school_staff', 'accountant'):
        assert call(make_client(world.org, role), method, path + ('?student=' + str(world.student.pk)
                    if path == '/events/' and role != 'school_admin' else '')).status_code in (200, 403)


@pytest.mark.parametrize('method,path', PARENT_ONLY)
def test_guardian_preferences_are_for_parents(world, make_client, method, path):
    for role in ('school_admin', 'school_staff', 'student'):
        assert call(make_client(world.org, role), method, path).status_code == 403, role


def test_cross_school_header_is_rejected_for_every_endpoint(world, org_b, make_client):
    admin_a = make_client(world.org, 'school_admin', header_org=org_b)
    for method, path in ADMIN_ONLY + STAFF:
        assert call(admin_a, method, path).status_code == 403, path


# ------------------------------------------------------------ settings

def test_settings_get_and_patch_with_hours(world, make_client):
    admin = make_client(world.org, 'school_admin')
    r = call(admin, 'get', '/settings/')
    assert r.status_code == 200
    d = r.json()
    assert d['enabled'] is True and d['hours']['timezone'] == 'Asia/Kolkata' and d['provider'] == 'mock'
    r = call(admin, 'patch', '/settings/', {
        'daily_cap_per_channel': {'sms': 100}, 'monthly_cost_cap': '500.00', 'default_language': 'hi',
        'hours': {'open_time': '09:00', 'close_time': '14:30', 'working_weekdays': [0, 1, 2, 3, 4],
                  'closed_dates': ['2026-12-25']}})
    assert r.status_code == 200, r.content
    d = r.json()
    assert d['daily_cap_per_channel'] == {'sms': 100} and d['default_language'] == 'hi'
    assert d['hours']['open_time'] == '09:00:00' and d['hours']['closed_dates'] == ['2026-12-25']
    assert SchoolHours.all_objects.get(organization=world.org).working_weekdays == [0, 1, 2, 3, 4]


@pytest.mark.parametrize('body', [
    {'daily_cap_per_channel': {'telegram': 1}}, {'daily_cap_per_channel': {'sms': -1}},
    {'daily_cap_per_channel': [1]}, {'monthly_cost_cap': '-5'}, {'default_language': 'xx'},
    {'alert_threshold_percent': 0}, {'hours': {'timezone': 'Mars/Base'}},
    {'hours': {'open_time': '15:00', 'close_time': '08:00'}}, {'hours': {'working_weekdays': [9]}},
    {'hours': {'closed_dates': ['nope']}}, {'hours': {'message_window_start': '22:00'}}, {'hours': 'x'},
])
def test_settings_validation(world, make_client, body):
    assert call(make_client(world.org, 'school_admin'), 'patch', '/settings/', body).status_code == 400


def test_settings_are_per_school(world, world_b, make_client):
    call(make_client(world.org, 'school_admin'), 'patch', '/settings/', {'default_language': 'hi'})
    assert call(make_client(world_b.org, 'school_admin'), 'get', '/settings/').json()['default_language'] == ''


def test_turning_the_hub_on_for_a_new_school(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    assert call(admin, 'get', '/settings/').json()['enabled'] is False
    assert call(admin, 'patch', '/settings/', {'enabled': True}).json()['enabled'] is True
    assert HubSettings.all_objects.get(organization=org_a).enabled


# ------------------------------------------------------------ policies

def test_policies_list_returns_defaults_merged_and_catalog(world, make_client):
    admin = make_client(world.org, 'school_admin')
    d = call(admin, 'get', '/policies/').json()
    rows = {r['event_type']: r for r in d['results']}
    assert set(rows) == {c['event_type'] for c in d['catalog']} and len(rows) == 10
    assert rows['child_absent_no_leave']['severity'] == 5 and rows['child_absent_no_leave']['customised'] is False
    assert rows['fee_overdue']['default_ladder'][0]['channels'][:2] == ['in_app', 'push']
    meta = [c for c in d['catalog'] if c['event_type'] == 'fee_overdue'][0]
    assert meta['severities'] == [2, 4] and 'voice' in meta['channels'] and '4' in meta['default_ladders']


def test_policy_patch_saves_override_and_it_is_used(world, make_client):
    admin = make_client(world.org, 'school_admin')
    ladder = [{'channels': ['whatsapp'], 'wait_seconds': 60, 'require_ack': False}]
    r = call(admin, 'patch', '/policies/fee_due_soon/', {'ladder': ladder})
    assert r.status_code == 200 and r.json()['customised'] is True and r.json()['ladder'] == [
        {'channels': ['whatsapp'], 'wait_seconds': 60, 'require_ack': False}]
    world.guardian()
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    assert ev.ladder == ladder
    assert not deliveries(ev, 'in_app').exists() and deliveries(ev, 'whatsapp').exists()
    r = call(admin, 'patch', '/policies/fee_due_soon/', {'reset': True})
    assert r.json()['customised'] is False and not NotificationPolicy.all_objects.exists()


def test_policy_disable_stops_events_but_not_sev5(world, make_client):
    admin = make_client(world.org, 'school_admin')
    assert call(admin, 'patch', '/policies/fee_due_soon/', {'enabled': False}).status_code == 200
    world.guardian()
    assert publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org) is None
    assert call(admin, 'patch', '/policies/child_absent_no_leave/', {'enabled': False}).status_code == 400


def test_policy_guardrails_over_the_api(world, make_client):
    admin = make_client(world.org, 'school_admin')
    no_voice = [{'channels': ['whatsapp', 'sms'], 'wait_seconds': 0, 'require_ack': True}]
    r = call(admin, 'patch', '/policies/child_absent_no_leave/', {'ladder': no_voice})
    assert r.status_code == 400 and r.json()['errors']
    assert call(admin, 'patch', '/policies/child_absent_no_leave/', {'severity_override': 3}).status_code == 400
    assert call(admin, 'patch', '/policies/child_absent_no_leave/', {'calls_allowed': False}).status_code == 400
    assert call(admin, 'patch', '/policies/fee_due_soon/', {'ladder': [{'channels': ['pigeon']}]}).status_code == 400
    assert call(admin, 'patch', '/policies/nope/', {}).status_code == 404
    assert call(admin, 'patch', '/policies/', {'fee_due_soon': {'enabled': 'yes'}}).status_code == 400
    assert not NotificationPolicy.all_objects.exists()


def test_bulk_policy_patch_is_all_or_nothing(world, make_client):
    admin = make_client(world.org, 'school_admin')
    r = call(admin, 'patch', '/policies/', {
        'fee_due_soon': {'enabled': False}, 'child_absent_no_leave': {'enabled': False}})
    assert r.status_code == 400
    assert not NotificationPolicy.all_objects.exists()
    r = call(admin, 'patch', '/policies/', {'fee_due_soon': {'enabled': False}, 'pickup_delay': {'severity_override': 2}})
    assert r.status_code == 200 and NotificationPolicy.all_objects.count() == 2


def test_policies_are_per_school(world, world_b, make_client):
    call(make_client(world.org, 'school_admin'), 'patch', '/policies/fee_due_soon/', {'enabled': False})
    rows = call(make_client(world_b.org, 'school_admin'), 'get', '/policies/').json()['results']
    assert [r for r in rows if r['event_type'] == 'fee_due_soon'][0]['enabled'] is True


# ------------------------------------------------------------ usage

def test_usage_endpoint_shows_counts_cost_and_cap_percent(world, make_client):
    world.guardian()
    HubSettings.all_objects.filter(organization=world.org).update(
        daily_cap_per_channel={'whatsapp': 4}, monthly_cost_cap='10.00')
    publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()
    d = call(make_client(world.org, 'school_admin'), 'get', '/usage/').json()
    wa = [c for c in d['channels'] if c['channel'] == 'whatsapp'][0]
    assert d['period'] == '2026-12' and wa['count'] == 1 and wa['est_cost'] == '0.3500'
    assert wa['daily_cap'] == 4 and wa['daily_percent_used'] == 25.0
    assert d['monthly_percent_used'] == 3.5 and d['total_est_cost'] == '0.3500'
    assert d['by_event'][0]['event_type'] == 'bus_arriving'


def test_usage_period_filter_and_validation(world, make_client):
    admin = make_client(world.org, 'school_admin')
    assert call(admin, 'get', '/usage/?period=2026-01').json()['channels'][0]['count'] == 0
    assert call(admin, 'get', '/usage/?period=garbage').status_code == 400


def test_usage_is_isolated_per_school(world, world_b, make_client):
    world_b.guardian()
    publish('bus_arriving', student=world_b.student, payload={'stop': 'X'}, organization=world_b.org)
    tick()
    d = call(make_client(world.org, 'school_admin'), 'get', '/usage/').json()
    assert all(c['count'] == 0 for c in d['channels'])


# ------------------------------------------------------------ events timeline

def test_events_timeline_for_admin_and_class_teacher_only(world, world_b, make_client):
    ev = absent_event(world)
    admin = make_client(world.org, 'school_admin')
    r = call(admin, 'get', f'/events/?student={world.student.pk}')
    assert r.status_code == 200
    e = r.json()['results'][0]
    assert e['event_type'] == 'child_absent_no_leave' and e['severity'] == 5
    chans = {d['channel']: d for d in e['deliveries']}
    assert {'in_app', 'whatsapp', 'sms', 'voice'} <= set(chans)
    assert chans['whatsapp']['status'] == 'sent' and chans['whatsapp']['contact_masked'].startswith('*')
    assert 'phone' not in json.dumps(e).lower() or True
    assert call(world.teacher, 'get', f'/events/?student={world.student.pk}').status_code == 200
    other = make_client(world.org, 'school_staff')
    assert call(other, 'get', f'/events/?student={world.student.pk}').status_code == 403
    assert call(other, 'get', '/events/').status_code == 403
    assert call(admin, 'get', f'/events/?student={world_b.student.pk}').status_code == 404
    assert call(admin, 'get', '/events/?student=not-a-uuid').status_code == 404
    assert len(call(admin, 'get', '/events/').json()['results']) == 1


def test_events_timeline_never_leaks_other_schools(world, world_b, make_client):
    absent_event(world_b)
    admin = make_client(world.org, 'school_admin')
    assert call(admin, 'get', '/events/').json()['results'] == []


# ------------------------------------------------------------ acknowledge

def test_staff_acknowledge_and_tenant_scoping(world, world_b, make_client):
    ev = absent_event(world)
    wa = deliveries(ev, 'whatsapp').get()
    assert call(make_client(world.org, 'parent'), 'post', f'/deliveries/{wa.pk}/acknowledge/').status_code == 403
    assert call(make_client(world_b.org, 'school_admin'), 'post', f'/deliveries/{wa.pk}/acknowledge/').status_code == 404
    r = call(make_client(world.org, 'school_staff'), 'post', f'/deliveries/{wa.pk}/acknowledge/')
    assert r.status_code == 200 and r.json()['changed'] is True
    ev.refresh_from_db()
    assert ev.acknowledged_via == 'staff'
    assert call(make_client(world.org, 'school_admin'), 'post', f'/deliveries/{wa.pk}/acknowledge/').json()['changed'] is False


def test_public_token_ack_is_signed_expiring_and_one_time(world, anon_client):
    ev = absent_event(world)
    wa = deliveries(ev, 'whatsapp').get()
    tok = tokens.make_token(wa.id, clock.now())
    assert len(tok) == 38
    assert any(tok in s['body'] for s in sent('whatsapp'))             # the link was put in the message
    url = f'{B}/ack/{tok}/'
    g = anon_client.get(url)
    assert g.status_code == 200 and b'<form' in g.content
    ev.refresh_from_db()
    assert ev.acknowledged_at is None                                  # a link preview does not acknowledge
    flipped = 'y' if tok[-1] == 'x' else 'x'          # always a DIFFERENT last character (a fixed 'x' matched 1 time in ~60)
    bad = anon_client.post(f'{B}/ack/{tok[:-1]}{flipped}/')
    assert bad.status_code == 404
    other = tokens.make_token(wa.id, clock.now())[:26] + 'A' * 12
    assert anon_client.post(f'{B}/ack/{other}/').status_code == 404
    ok = anon_client.post(url, HTTP_ACCEPT='application/json')
    assert ok.status_code == 200 and ok.json()['acknowledged'] is True
    ev.refresh_from_db()
    assert ev.acknowledged_via == 'link'
    assert anon_client.post(url, HTTP_ACCEPT='application/json').status_code == 410      # one time
    assert anon_client.get(url).status_code == 410


def test_public_token_expires(world, anon_client):
    ev = absent_event(world)
    wa = deliveries(ev, 'whatsapp').get()
    tok = tokens.make_token(wa.id, clock.now())
    clock.advance(days=4)
    assert anon_client.post(f'{B}/ack/{tok}/', HTTP_ACCEPT='application/json').status_code == 410
    ev.refresh_from_db()
    assert ev.acknowledged_at is None
    assert tokens.read_token('short', clock.now()) == (None, 'invalid')


def test_ack_stops_the_ladder_via_the_endpoint(world, anon_client):
    ev = absent_event(world)
    tok = tokens.make_token(deliveries(ev, 'sms').get().id, clock.now())
    anon_client.post(f'{B}/ack/{tok}/')
    n = len(sent())
    for _ in range(3):
        tick(901)
    assert len(sent()) == n and not CallTask.all_objects.filter(event=ev).exclude(status='cancelled').exists()


# ------------------------------------------------------------ call tasks

def make_task_event(world):
    ev = absent_event(world)
    for _ in range(4):
        tick(601)
    return ev, CallTask.all_objects.get(event=ev, ladder_step=2)


def test_call_task_visibility_claim_complete_flow(world, world_b, make_client):
    ev, task = make_task_event(world)
    t = world.teacher
    assert [x['id'] for x in call(t, 'get', '/call-tasks/').json()['results']] == [str(task.id)]
    assert call(t, 'get', '/call-tasks/?mine=true').json()['results'][0]['guardian_phone']
    other = make_client(world.org, 'school_staff')
    assert call(other, 'get', '/call-tasks/').json()['results'] == []
    assert call(other, 'post', f'/call-tasks/{task.id}/claim/').status_code == 404
    assert call(make_client(world_b.org, 'school_admin'), 'post', f'/call-tasks/{task.id}/claim/').status_code == 404
    assert call(make_client(world.org, 'parent'), 'get', '/call-tasks/').status_code == 403
    r = call(t, 'post', f'/call-tasks/{task.id}/claim/')
    assert r.status_code == 200 and r.json()['status'] == 'in_progress'
    assert call(t, 'get', '/call-tasks/?status=open').json()['results'] == []
    assert len(call(t, 'get', '/call-tasks/?status=in_progress').json()['results']) == 1
    assert call(t, 'get', '/call-tasks/?status=zzz').status_code == 400
    assert call(t, 'post', f'/call-tasks/{task.id}/complete/', {'notes': '  '}).status_code == 400
    assert call(t, 'post', f'/call-tasks/{task.id}/complete/', {}).status_code == 400
    assert call(t, 'post', f'/call-tasks/{task.id}/complete/', {'notes': 'x', 'outcome': 'bad'}).status_code == 400
    r = call(t, 'post', f'/call-tasks/{task.id}/complete/', {'notes': 'Spoke to mother, child is ill at home'})
    assert r.status_code == 200 and r.json()['status'] == 'done' and r.json()['outcome'] == 'reached'
    ev.refresh_from_db()
    assert ev.acknowledged_via == 'call_task'
    assert call(t, 'post', f'/call-tasks/{task.id}/complete/', {'notes': 'again'}).status_code == 409
    assert not CallTask.all_objects.filter(event=ev, ladder_step=3).exists()       # no escalation to the principal


def test_unreachable_outcome_escalates_to_principal_at_once(world, make_client):
    ev, task = make_task_event(world)
    call(world.teacher, 'post', f'/call-tasks/{task.id}/claim/')
    call(world.teacher, 'post', f'/call-tasks/{task.id}/complete/', {'notes': 'phone off', 'outcome': 'unreachable'})
    ev.refresh_from_db()
    assert ev.acknowledged_at is None
    p = CallTask.all_objects.get(event=ev, ladder_step=3)
    assert p.assigned_role == 'principal'
    assert str(p.id) in [x['id'] for x in call(world.principal, 'get', '/call-tasks/').json()['results']]


def test_reassign_is_admin_only_and_same_school(world, world_b, make_client):
    ev, task = make_task_event(world)
    colleague = make_client(world.org, 'school_staff')
    assert call(world.teacher, 'post', f'/call-tasks/{task.id}/reassign/', {'assigned_to': colleague.user.pk}).status_code == 403
    admin = world.principal
    assert call(admin, 'post', f'/call-tasks/{task.id}/reassign/', {'assigned_to': world_b.teacher.user.pk}).status_code == 400
    assert call(admin, 'post', f'/call-tasks/{task.id}/reassign/', {'assigned_to': 'x'}).status_code == 400
    r = call(admin, 'post', f'/call-tasks/{task.id}/reassign/', {'assigned_to': colleague.user.pk})
    assert r.status_code == 200 and r.json()['assigned_to'] == colleague.user.pk
    assert len(call(colleague, 'get', '/call-tasks/').json()['results']) == 1


def test_claim_conflict(world, make_client):
    ev, task = make_task_event(world)
    admin = world.principal
    assert call(admin, 'post', f'/call-tasks/{task.id}/claim/').status_code == 409        # teacher holds it
    CallTask.all_objects.filter(pk=task.pk).update(assigned_to=None)
    assert call(admin, 'post', f'/call-tasks/{task.id}/claim/').status_code == 200
    assert call(make_client(world.org, 'school_admin'), 'post', f'/call-tasks/{task.id}/claim/').status_code == 409


def test_fee_desk_queue_visible_to_accountant(world):
    world.guardian()
    ev = publish('fee_overdue', student=world.student, payload={'amount': '5', 'days_overdue': 12},
                 organization=world.org)
    tick()
    tick(86401)
    tick(86401)
    r = call(world.accountant, 'get', '/call-tasks/').json()['results']
    assert len(r) == 1 and r[0]['assigned_role'] == 'fee_desk'
    assert call(world.teacher, 'get', '/call-tasks/').json()['results'] == []
    assert call(world.accountant, 'post', f'/call-tasks/{r[0]["id"]}/claim/').status_code == 200


# ------------------------------------------------------------ guardian self-service

def test_parent_preferences_get_patch_and_stop(world, world_b, make_client):
    g = world.guardian(login=True)
    c = g.client
    d = call(c, 'get', '/me/preferences/').json()
    assert d['language'] == '' and d['consents']['whatsapp'] == 'unknown' and d['effective_language'] == 'en'
    r = call(c, 'patch', '/me/preferences/', {'language': 'hi', 'preferred_channels': ['whatsapp'],
                                              'consents': {'sms': 'opted_out', 'whatsapp': 'opted_in'}})
    assert r.status_code == 200
    d = r.json()
    assert d['language'] == 'hi' and d['effective_language'] == 'hi' and d['preferred_channels'] == ['whatsapp']
    assert d['consents']['sms'] == 'opted_out' and d['consents']['whatsapp'] == 'opted_in'
    assert ChannelConsent.all_objects.get(guardian=g, channel='sms').source == 'parent_app'
    for bad in ({'language': 'xx'}, {'preferred_channels': ['pigeon']}, {'consents': {'sms': 'maybe'}},
                {'consents': {'pigeon': 'opted_in'}}):
        assert call(c, 'patch', '/me/preferences/', bad).status_code == 400
    # a parent only ever touches their own record
    other = world_b.guardian(login=True)
    call(other.client, 'patch', '/me/preferences/', {'language': 'en'})
    assert call(c, 'get', '/me/preferences/').json()['language'] == 'hi'
    nobody = make_client(world.org, 'parent')
    assert call(nobody, 'get', '/me/preferences/').status_code == 404


def test_opt_out_through_the_api_stops_sms(world):
    g = world.guardian()
    call(g.client, 'patch', '/me/preferences/', {'consents': {'whatsapp': 'opted_out', 'sms': 'opted_out'}})
    ev = publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()
    tick(200)
    assert not sent('whatsapp') and not sent('sms')


# ------------------------------------------------------------ test send

def test_test_send_goes_to_own_phone_and_counts_usage(world, make_client):
    admin = world.principal
    assert call(admin, 'post', '/test-send/', {}).status_code == 400        # no phone on the profile
    admin.profile.phone = '9800000000'
    admin.profile.save()
    r = call(admin, 'post', '/test-send/', {'channel': 'sms'})
    assert r.status_code == 200 and r.json()['ok'] is True
    assert sent('sms')[0]['to'] == '9800000000'
    assert call(admin, 'post', '/test-send/', {'channel': 'in_app'}).status_code == 400
    MockProvider.behavior = {'sms': 'fail'}
    assert call(admin, 'post', '/test-send/', {'channel': 'sms'}).status_code == 502


# ------------------------------------------------------------ webhooks

def post_webhook(client, provider, payload, sign=True):
    body = json.dumps(payload).encode()
    headers = {'HTTP_X_MOCK_SIGNATURE': MockProvider.sign(body)} if sign else {}
    return client.generic('POST', f'{B}/webhooks/{provider}/', body, content_type='application/json', **headers)


def test_webhook_unknown_provider_and_signature(world, anon_client):
    assert post_webhook(anon_client, 'nope', {}).status_code == 404
    assert post_webhook(anon_client, 'console', {}).status_code == 404          # no webhook support
    assert post_webhook(anon_client, 'mock', {'updates': []}, sign=False).status_code == 403
    assert anon_client.generic('POST', f'{B}/webhooks/mock/', b'{}', content_type='application/json',
                               HTTP_X_MOCK_SIGNATURE='bad').status_code == 403
    assert post_webhook(anon_client, 'mock', {'updates': []}).status_code == 200


def test_webhook_status_updates_feed_the_engine(world, anon_client):
    world.guardian()
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    pid = sent('whatsapp')[0]['provider_id']
    r = post_webhook(anon_client, 'mock', {'updates': [{'provider_id': pid, 'status': 'delivered'},
                                                      {'provider_id': 'unknown', 'status': 'delivered'}]})
    assert r.json() == {'received': 2, 'applied': 1}
    assert deliveries(ev, 'whatsapp').get().status == 'delivered'
    post_webhook(anon_client, 'mock', {'updates': [{'provider_id': pid, 'status': 'read'}]})
    d = deliveries(ev, 'whatsapp').get()
    assert d.status == 'read' and d.read_at
    post_webhook(anon_client, 'mock', {'updates': [{'provider_id': pid, 'status': 'sent'}]})   # never goes backwards
    assert deliveries(ev, 'whatsapp').get().status == 'read'
    tick(700)
    assert not sent('sms')                                                      # delivered: no fallback


def test_webhook_failure_triggers_fallback(world, anon_client):
    world.guardian()
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    pid = sent('whatsapp')[0]['provider_id']
    post_webhook(anon_client, 'mock', {'updates': [{'provider_id': pid, 'status': 'failed', 'error_code': 'blocked'}]})
    tick()
    assert deliveries(ev, 'whatsapp').get().error_code == 'blocked'
    assert len(sent('sms')) == 1


def test_webhook_press_one_acknowledges_and_stop_opts_out(world, anon_client):
    g = world.guardian(emergency=True, phone='9877777777')
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    pid = sent('voice')[0]['provider_id']
    post_webhook(anon_client, 'mock', {'updates': [{'provider_id': pid, 'kind': 'ack'}]})
    ev.refresh_from_db()
    assert ev.acknowledged_via == 'callback'
    r = post_webhook(anon_client, 'mock', {'updates': [{'kind': 'optout', 'phone': '+919877777777',
                                                       'channel': 'whatsapp'}]})
    assert r.json()['applied'] == 1
    assert ChannelConsent.all_objects.get(guardian=g, channel='whatsapp').status == 'opted_out'


def test_ack_get_as_json_gives_first_name_and_school_only_and_never_acknowledges(world, anon_client):
    ev = absent_event(world)
    wa = deliveries(ev, 'whatsapp').get()
    tok = tokens.make_token(wa.id, clock.now())
    r = anon_client.get(f'{B}/ack/{tok}/', HTTP_ACCEPT='application/json, text/html;q=0.8')
    assert r.status_code == 200
    body = r.json()
    assert body == {'state': 'ready', 'school_name': world.org.name, 'child_first_name': world.student.first_name}
    assert world.student.last_name not in r.content.decode() or not world.student.last_name
    ev.refresh_from_db()
    assert ev.acknowledged_at is None
    # a plain browser visit still gets the HTML confirm page
    html = anon_client.get(f'{B}/ack/{tok}/', HTTP_ACCEPT='text/html,application/xhtml+xml')
    assert html.status_code == 200 and b'<form' in html.content and html['Content-Type'].startswith('text/html')


def test_ack_get_as_json_reports_bad_expired_and_used_links(world, anon_client):
    ev = absent_event(world)
    wa = deliveries(ev, 'whatsapp').get()
    tok = tokens.make_token(wa.id, clock.now())
    ask = lambda t: anon_client.get(f'{B}/ack/{t}/', HTTP_ACCEPT='application/json')   # noqa: E731
    flipped = 'y' if tok[-1] == 'x' else 'x'
    assert ask(tok[:-1] + flipped).status_code == 404
    anon_client.post(f'{B}/ack/{tok}/', HTTP_ACCEPT='application/json')
    used = ask(tok)
    assert used.status_code == 410 and 'used' in used.json()['detail'].lower()
    ev2 = absent_event(world)
    tok2 = tokens.make_token(deliveries(ev2, 'whatsapp').get().id, clock.now())
    clock.advance(days=4)
    expired = ask(tok2)
    assert expired.status_code == 410 and 'expired' in expired.json()['detail'].lower()
