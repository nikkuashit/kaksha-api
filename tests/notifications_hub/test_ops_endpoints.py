"""GET /notifications/hub/health/ and /deliveries/ for the web screens; secrets and numbers never leak."""
import logging

import pytest

from notifications.hub import clock, engine, publish
from notifications.models import MessageTemplateMap, NotificationDelivery, WorkerLock
from tests.notifications_hub.conftest import deliveries, tick
from tests.notifications_hub.msg91_helpers import (
    KEY, PARENT_PHONE, SECRET, approve_templates, configure_msg91,
)

pytestmark = pytest.mark.django_db
B = '/notifications/hub'
FEE = {'amount': '1000.00', 'due_date': '2026-12-20'}


def get(client, path):
    return client.get(B + path)


@pytest.mark.parametrize('path', ['/health/', '/deliveries/'])
def test_admin_only(world, make_client, anon_client, path):
    assert get(world.principal, path).status_code == 200
    assert get(anon_client, path).status_code in (401, 403)
    for role in ('school_staff', 'accountant', 'parent'):
        assert get(make_client(world.org, role), path).status_code == 403


def test_health_mock_provider_before_the_worker_ever_ran(world):
    d = get(world.principal, '/health/').json()
    assert d['provider'] == 'mock' and d['provider_mode'] == 'mock' and d['test_mode'] is False
    assert d['enabled'] is True and d['last_worker_run'] is None and d['worker_stale'] is True
    assert d['queue'] == {'queued': 0, 'held': 0, 'due_now': 0} and d['failures_24h'] == 0
    assert d['templates']['total'] == 0


def test_health_reports_msg91_mode_templates_worker_queue_and_failures(world, settings):
    configure_msg91(settings)
    world.guardian(phone=PARENT_PHONE)
    publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    d = get(world.principal, '/health/').json()
    assert d['queue']['queued'] >= 1 and d['queue']['due_now'] >= 1
    tick()                                                  # no approved templates: whatsapp and sms fail
    d = get(world.principal, '/health/').json()
    assert d['provider'] == 'msg91' and d['provider_mode'] == 'sandbox' and d['test_mode'] is True
    assert d['test_numbers_configured'] == 1 and d['webhook_secret_configured'] is True
    assert all(v['ready'] for v in d['channels_ready'].values())
    assert d['last_worker_run'] and d['worker_stale'] is False
    assert d['failures_24h'] == 2 and d['failures_by_code'] == {'template_not_approved': 2}
    approve_templates(channels=('sms',), languages=('en',))
    d = get(world.principal, '/health/').json()
    assert d['templates']['by_status']['approved'] > 0 and d['templates']['by_channel']['sms']['approved'] > 0
    settings.NOTIFY_PROVIDER_TEST_MODE = False
    settings.MSG91_VOICE_CALLER_ID = ''
    d = get(world.principal, '/health/').json()
    assert d['provider_mode'] == 'live' and d['channels_ready']['voice'] == {
        'ready': False, 'missing_settings': ['MSG91_VOICE_CALLER_ID']}


def test_worker_goes_stale_after_five_minutes(world):
    tick()
    assert get(world.principal, '/health/').json()['worker_stale'] is False
    clock.advance(301)
    assert get(world.principal, '/health/').json()['worker_stale'] is True


def test_health_never_contains_keys_secrets_or_phone_numbers(world, settings):
    configure_msg91(settings)
    world.guardian(phone=PARENT_PHONE)
    publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    text = get(world.principal, '/health/').content.decode() + get(world.principal, '/deliveries/').content.decode()
    for secret in (KEY, SECRET, PARENT_PHONE, '919800000000', '1101000000000012345', 'KAKSHA'):
        assert secret not in text


def test_health_is_per_school(world, world_b, settings):
    world_b.guardian()
    publish('fee_due_soon', student=world_b.student, payload=dict(FEE), organization=world_b.org)
    d = get(world.principal, '/health/').json()
    assert d['queue']['queued'] == 0


def test_deliveries_list_filters_and_paging(world):
    world.guardian()
    publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()
    d = get(world.principal, '/deliveries/').json()
    assert d['count'] >= 5 and {'count', 'next', 'previous', 'results'} <= set(d)
    row = d['results'][0]
    assert {'id', 'channel', 'status', 'event_type', 'severity', 'student_name', 'contact_masked', 'error_code',
            'created_at', 'event_id'} <= set(row)
    only_wa = get(world.principal, '/deliveries/?channel=whatsapp').json()
    assert only_wa['count'] == 2 and {r['channel'] for r in only_wa['results']} == {'whatsapp'}
    bus = get(world.principal, '/deliveries/?event_type=bus_arriving&status=sent').json()
    assert bus['count'] >= 1 and {r['event_type'] for r in bus['results']} == {'bus_arriving'}
    assert {r['status'] for r in bus['results']} == {'sent'}
    page = get(world.principal, '/deliveries/?page_size=2').json()
    assert len(page['results']) == 2 and page['next']
    assert get(world.principal, '/deliveries/?page_size=2&page=2').json()['results'][0]['id'] != page['results'][0]['id']
    for bad in ('status=nope', 'channel=fax', 'event_type=zzz'):
        assert get(world.principal, f'/deliveries/?{bad}').status_code == 400


def test_deliveries_are_isolated_per_school(world, world_b):
    world.guardian()
    world_b.guardian()
    publish('bus_arriving', student=world.student, payload={'stop': 'A'}, organization=world.org)
    publish('bus_arriving', student=world_b.student, payload={'stop': 'B'}, organization=world_b.org)
    tick()
    mine = {r['id'] for r in get(world.principal, '/deliveries/').json()['results']}
    theirs = {str(i) for i in NotificationDelivery.all_objects.filter(organization=world_b.org).values_list('id', flat=True)}
    assert mine and not mine & theirs


def test_existing_endpoints_are_unchanged(world):
    for path in ('/settings/', '/policies/', '/usage/', '/events/', '/call-tasks/'):
        assert get(world.principal, path).status_code == 200


def test_logs_during_a_send_cycle_hold_no_secrets_or_numbers(world, settings, caplog, monkeypatch):
    from notifications.hub.adapters import aggregator
    from tests.notifications_hub.msg91_helpers import AutoHTTP
    configure_msg91(settings)
    monkeypatch.setattr(aggregator.requests, 'post', AutoHTTP())
    approve_templates(languages=('en',))
    world.guardian(emergency=True, phone=PARENT_PHONE)
    with caplog.at_level(logging.DEBUG):
        publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                organization=world.org)
        tick()
        tick(700)
        get(world.principal, '/health/')
    for secret in (KEY, SECRET, PARENT_PHONE, '91' + PARENT_PHONE, 'Aarav'):
        assert secret not in caplog.text
