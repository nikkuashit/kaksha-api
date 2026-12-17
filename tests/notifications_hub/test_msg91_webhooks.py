"""POST /notifications/hub/webhooks/msg91/: auth, parsing into the engine, idempotency, keypad digits, voice minutes."""
import hashlib
import hmac
import json

import pytest

from notifications.hub import clock, engine, publish
from notifications.hub.adapters import aggregator
from notifications.hub.adapters.base import StatusUpdate
from notifications.models import CallTask, ChannelConsent, NotificationDelivery, NotificationEvent, UsageLedger
from tenants import pricing_engine
from tests.notifications_hub.conftest import deliveries, tick
from tests.notifications_hub.msg91_helpers import (
    PARENT_PHONE, SECRET, AutoHTTP, approve_templates, configure_msg91, fixture,
)
from tests.notifications_hub.test_msg91_engine import live  # noqa: F401  (fixture)

pytestmark = pytest.mark.django_db
URL = '/notifications/hub/webhooks/msg91/'
HOOKS = fixture('msg91_webhooks.json')
FEE = {'amount': '1000.00', 'due_date': '2026-12-20'}


def post(client, payload, secret=SECRET, signature=None, raw=None):
    body = raw if raw is not None else json.dumps(payload).encode()
    extra = {}
    if secret is not None:
        extra['HTTP_X_KAKSHA_WEBHOOK_SECRET'] = secret
    if signature is not None:
        extra['HTTP_X_MSG91_SIGNATURE'] = signature
    return client.generic('POST', URL, body, content_type='application/json', **extra)


def absent(world, **guardian_kw):
    approve_templates(languages=('en',))
    g = world.guardian(emergency=True, phone=PARENT_PHONE, **guardian_kw)
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    return g, ev


def voice_delivery(ev):
    return deliveries(ev, 'voice').get()


# ------------------------------------------------------------------ authentication

def test_requires_the_shared_secret_or_a_valid_signature(world, live, anon_client):
    assert post(anon_client, [], secret=None).status_code == 403
    assert post(anon_client, [], secret='wrong').status_code == 403
    assert post(anon_client, [], secret='').status_code == 403
    assert post(anon_client, []).status_code == 200
    body = json.dumps([]).encode()
    good = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert post(anon_client, None, secret=None, signature=good, raw=body).status_code == 200
    assert post(anon_client, None, secret=None, signature=good.upper(), raw=body).status_code == 200
    assert post(anon_client, None, secret=None, signature='00' * 32, raw=body).status_code == 403
    other = hmac.new(b'other', body, hashlib.sha256).hexdigest()
    assert post(anon_client, None, secret=None, signature=other, raw=body).status_code == 403
    assert post(anon_client, None, secret='wrong', signature=other, raw=body).status_code == 403


def test_closed_when_no_secret_is_configured(world, live, anon_client, settings):
    settings.MSG91_WEBHOOK_SECRET = ''
    assert post(anon_client, [], secret='').status_code == 403
    assert post(anon_client, [], secret='anything').status_code == 403
    body = b'[]'
    sig = hmac.new(b'', body, hashlib.sha256).hexdigest()
    assert post(anon_client, None, secret=None, signature=sig, raw=body).status_code == 403


def test_secret_and_signature_are_compared_in_constant_time(world, live, anon_client, monkeypatch):
    calls = []
    real = hmac.compare_digest
    monkeypatch.setattr(aggregator.hmac, 'compare_digest', lambda a, b: calls.append(1) or real(a, b))
    post(anon_client, [], secret='nope')
    post(anon_client, None, secret=None, signature='ab' * 32, raw=b'[]')
    assert len(calls) == 2


def test_get_is_not_allowed_and_garbage_is_harmless(world, live, anon_client):
    assert anon_client.get(URL).status_code == 405
    r = post(anon_client, None, raw=b'not json at all')
    assert r.status_code == 200 and r.json() == {'received': 0, 'applied': 0}


# ------------------------------------------------------------------ delivery receipts

def test_whatsapp_receipts_drive_sent_delivered_read_and_are_idempotent(world, live, anon_client):
    approve_templates(channels=('whatsapp',), languages=('en',))
    world.guardian(phone=PARENT_PHONE)
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    pid = deliveries(ev, 'whatsapp').get().provider_message_id
    delivered = {**HOOKS['whatsapp_delivered'], 'request_id': pid}
    r1 = post(anon_client, delivered)
    r2 = post(anon_client, delivered)                           # the same receipt twice
    assert r1.json() == {'received': 1, 'applied': 1} and r2.json() == {'received': 1, 'applied': 0}
    d = deliveries(ev, 'whatsapp').get()
    assert d.status == 'delivered' and d.delivered_at
    first_ts = d.delivered_at
    post(anon_client, {**HOOKS['whatsapp_read'], 'request_id': pid})
    d.refresh_from_db()
    assert d.status == 'read' and d.read_at and d.delivered_at == first_ts
    post(anon_client, {**HOOKS['whatsapp_sent'], 'request_id': pid})            # late "sent": never goes backwards
    post(anon_client, {**HOOKS['whatsapp_delivered'], 'request_id': pid})
    d.refresh_from_db()
    assert d.status == 'read'
    tick(700)
    assert not live.of('sms')                                                   # delivered: no fallback


def test_failed_receipt_triggers_the_sms_fallback_and_duplicate_failure_is_a_no_op(world, live, anon_client):
    approve_templates(channels=('whatsapp', 'sms'), languages=('en',))
    world.guardian(phone=PARENT_PHONE)
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    pid = deliveries(ev, 'whatsapp').get().provider_message_id
    failed = {**HOOKS['whatsapp_failed'], 'request_id': pid}
    assert post(anon_client, failed).json()['applied'] == 1
    assert post(anon_client, failed).json()['applied'] == 0
    tick()
    assert deliveries(ev, 'whatsapp').get().error_code == 'wa_131026'
    assert len(live.of('sms')) == 1


def test_sms_dlr(world, live, anon_client):
    approve_templates(channels=('sms',), languages=('en',))
    world.guardian(phone=PARENT_PHONE)
    ev = publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick(200)
    d = deliveries(ev, 'sms').get()
    dlr = json.loads(json.dumps(HOOKS['sms_delivered']))
    dlr[0]['requestId'] = d.provider_message_id
    assert post(anon_client, dlr).json()['applied'] == 1
    d.refresh_from_db()
    assert d.status == 'delivered'


def test_receipts_for_unknown_ids_and_other_providers_change_nothing(world, live, anon_client):
    world.guardian(phone=PARENT_PHONE)
    assert post(anon_client, HOOKS['whatsapp_delivered']).json() == {'received': 1, 'applied': 0}
    assert post(anon_client, HOOKS['voice_answered_press1']).json() == {'received': 1, 'applied': 0}


# ------------------------------------------------------------------ keypad: 1 acknowledges, 2 asks for a call-back

def test_press_1_acknowledges_the_event_and_stops_the_ladder(world, live, anon_client):
    g, ev = absent(world)
    d = voice_delivery(ev)
    report = {**HOOKS['voice_answered_press1'], 'call_id': d.provider_message_id}
    assert post(anon_client, report).json()['applied'] >= 1
    ev.refresh_from_db()
    assert ev.acknowledged_via == 'keypad' and ev.acknowledged_at
    d.refresh_from_db()
    assert d.status == 'acknowledged'
    n_calls = len(live.calls)
    tick(1200)
    assert len(live.calls) == n_calls and not CallTask.all_objects.filter(event=ev).exists()
    assert post(anon_client, report).json()['applied'] == 0                  # idempotent


def test_press_2_requests_a_callback_task_for_staff_and_stops_repeat_calls(world, live, anon_client):
    g, ev = absent(world)
    d = voice_delivery(ev)
    report = {**HOOKS['voice_answered_press2'], 'call_id': d.provider_message_id}
    assert post(anon_client, report).json()['applied'] >= 1
    post(anon_client, report)                                                # twice: still ONE task
    ev.refresh_from_db()
    assert ev.acknowledged_via == 'keypad'
    [task] = CallTask.all_objects.filter(event=ev)
    assert task.reason == engine.CALLBACK_REASON and task.status == 'open'
    assert task.assigned_role == 'class_teacher' and task.assigned_to == world.teacher.user
    assert task.guardian_phone == PARENT_PHONE and task.organization == world.org
    n_calls = len(live.calls)
    tick(1200)
    assert len(live.calls) == n_calls


def test_other_digits_and_missing_digit_do_not_acknowledge(world, live, anon_client):
    g, ev = absent(world)
    d = voice_delivery(ev)
    post(anon_client, {'channel': 'voice', 'call_id': d.provider_message_id, 'call_status': 'completed',
                       'duration': 12, 'dtmf': '5'})
    ev.refresh_from_db()
    assert ev.acknowledged_at is None and not CallTask.all_objects.filter(event=ev).exists()
    assert deliveries(ev, 'voice').get().status == 'delivered'


# ------------------------------------------------------------------ inbound STOP

def test_inbound_stop_opts_the_number_out_of_whatsapp(world, live, anon_client):
    g = world.guardian(phone=PARENT_PHONE)
    r = post(anon_client, {**HOOKS['whatsapp_stop'], 'from': '91' + PARENT_PHONE})
    assert r.json() == {'received': 1, 'applied': 1}
    assert ChannelConsent.all_objects.get(guardian=g, channel='whatsapp').status == 'opted_out'
    assert not ChannelConsent.all_objects.filter(guardian=g, channel='sms').exists()


# ------------------------------------------------------------------ voice usage in whole MINUTES

def voice_usage(org):
    return UsageLedger.all_objects.filter(organization=org, channel='voice').first()


def test_send_books_one_minute_and_the_receipt_trues_it_up(world, live, anon_client):
    g, ev = absent(world)
    d = voice_delivery(ev)
    assert d.usage_units == 1 and voice_usage(world.org).count == 1
    assert d.cost_estimate == 1                                             # one minute at 1.00/min
    post(anon_client, {'channel': 'voice', 'call_id': d.provider_message_id, 'call_status': 'completed',
                       'duration': 125})                                    # 2 min 5 s -> 3 minutes
    d.refresh_from_db()
    assert d.usage_units == 3 and d.cost_estimate == 3
    row = voice_usage(world.org)
    assert row.count == 3 and row.est_cost == 3 and row.event_type == 'child_absent_no_leave'
    assert row.period == '2026-12'


@pytest.mark.parametrize('seconds,minutes', [(0, 1), (1, 1), (37, 1), (60, 1), (61, 2), (120, 2), (121, 3), (3599, 60)])
def test_minutes_are_ceil_of_seconds_with_a_minimum_of_one(seconds, minutes):
    assert engine.voice_minutes(seconds) == minutes


def test_duplicate_and_shorter_receipts_never_double_count(world, live, anon_client):
    g, ev = absent(world)
    d = voice_delivery(ev)
    rep = {'channel': 'voice', 'call_id': d.provider_message_id, 'call_status': 'completed', 'duration': 61}
    post(anon_client, rep)
    post(anon_client, rep)
    post(anon_client, {**rep, 'duration': 30})                              # an older/shorter receipt
    assert voice_usage(world.org).count == 2
    post(anon_client, {**rep, 'duration': 200})                             # a corrected longer one: +2
    assert voice_usage(world.org).count == 4 and deliveries(ev, 'voice').get().usage_units == 4


def test_an_unanswered_call_still_counts_the_one_minute_minimum(world, live, anon_client):
    g, ev = absent(world)
    d = voice_delivery(ev)
    post(anon_client, {**HOOKS['voice_no_answer'], 'call_id': d.provider_message_id})
    d.refresh_from_db()
    assert d.status == 'failed' and d.error_code == 'no_answer'
    assert voice_usage(world.org).count == 1 and d.usage_units == 1


def test_whatsapp_and_sms_stay_one_unit_per_message(world, live, anon_client):
    absent(world)
    rows = {r.channel: r.count for r in UsageLedger.all_objects.filter(organization=world.org)}
    assert {k: rows[k] for k in ('whatsapp', 'sms', 'voice')} == {'whatsapp': 1, 'sms': 1, 'voice': 1}


def test_voice_usage_is_isolated_per_school(world, world_b, live, anon_client):
    g, ev = absent(world)
    d = voice_delivery(ev)
    post(anon_client, {'channel': 'voice', 'call_id': d.provider_message_id, 'call_status': 'completed',
                       'duration': 300})
    assert voice_usage(world.org).count == 5 and voice_usage(world_b.org) is None


def test_pricing_engine_reads_voice_minutes(world, live, anon_client):
    g, ev = absent(world)
    d = voice_delivery(ev)
    post(anon_client, {'channel': 'voice', 'call_id': d.provider_message_id, 'call_status': 'completed',
                       'duration': 185})                                    # 4 minutes
    usage = pricing_engine.usage_for([world.org.id], '2026-12')[world.org.id]
    assert (usage['whatsapp'], usage['sms'], usage['voice']) == (1, 1, 4)    # voice = MINUTES, not calls
    quote = pricing_engine.compute_quote(student_count=10, usage=usage)
    assert quote['usage']['voice']['used'] == 4


def test_usage_endpoint_labels_voice_as_minutes(world, live, anon_client, make_client):
    g, ev = absent(world)
    admin = make_client(world.org, 'school_admin')
    data = admin.get('/notifications/hub/usage/?period=2026-12').json()
    units = {c['channel']: c['unit'] for c in data['channels']}
    assert units['voice'] == 'minutes' and units['sms'] == 'messages'


def test_mock_provider_receipts_can_meter_voice_too(world, anon_client):
    world.guardian(emergency=True)
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    d = voice_delivery(ev)
    engine.apply_status_update(StatusUpdate(provider='mock', provider_id=d.provider_message_id, status='delivered',
                                            duration_seconds=90))
    assert voice_usage(world.org).count == 2
