"""The hub engine on the MSG91 adapter: approval gating, language fallback, ladder fallback, test mode, retries."""
import json
import logging

import pytest

from notifications.hub import clock, publish
from notifications.hub.adapters import MockProvider, aggregator
from notifications.models import GuardianNotificationPreference, HubSettings, NotificationDelivery
from tenants.models import AuditLog
from tests.notifications_hub.conftest import deliveries, enable_hub, sent, tick
from tests.notifications_hub.msg91_helpers import (
    PARENT_MSISDN, PARENT_PHONE, AutoHTTP, approve_templates, configure_msg91, fixture,
)

pytestmark = pytest.mark.django_db
SEND = fixture('msg91_send_responses.json')
FEE = {'amount': '1000.00', 'due_date': '2026-12-20'}


@pytest.fixture
def live(settings, monkeypatch):
    """msg91 selected, test mode ON with PARENT_PHONE whitelisted, fake HTTP, no sleeping."""
    configure_msg91(settings)
    monkeypatch.setattr(aggregator, '_sleep', lambda s: None)
    http = AutoHTTP()
    monkeypatch.setattr(aggregator.requests, 'post', http)
    return http


def fee_event(world, **kw):
    world.guardian(phone=PARENT_PHONE, **kw)
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    return ev


def status(ev, channel):
    return sorted(deliveries(ev, channel).values_list('status', 'error_code'))


# ------------------------------------------------------------------ approval gating

def test_nothing_is_sent_without_approved_templates_and_a_warning_is_logged(world, live, caplog):
    with caplog.at_level(logging.WARNING, logger='kaksha.notify'):
        ev = fee_event(world)
        tick(1)
    assert live.calls == []
    assert status(ev, 'whatsapp') == [('failed', 'template_not_approved')]
    assert status(ev, 'sms') == [('failed', 'template_not_approved')]
    assert 'no approved template for fee_due_soon/whatsapp' in caplog.text


def test_unapproved_statuses_never_send(world, live):
    from notifications.models import MessageTemplateMap
    approve_templates(channels=('whatsapp',))
    world.guardian(phone=PARENT_PHONE)
    for st in ('draft', 'submitted', 'rejected'):
        MessageTemplateMap.objects.filter(channel='whatsapp').update(approval_status=st)
        publish('bus_arriving', student=world.student, payload={'stop': st}, organization=world.org, subject_key=st)
        tick()
        assert not live.of('whatsapp'), st


def test_failed_channel_falls_back_to_the_next_ladder_channel(world, live):
    approve_templates(channels=('sms',), languages=('en',))      # whatsapp not approved at all
    ev = fee_event(world)
    assert status(ev, 'whatsapp') == [('failed', 'template_not_approved')]
    assert status(ev, 'sms') == [('sent', '')]                  # the sms step follows immediately
    [body] = live.of('sms')
    assert body['template_id'] == 'MSG91-fee_due_soon-sms-en'
    assert body['recipients'][0]['mobiles'] == PARENT_MSISDN


def test_approved_but_incomplete_sms_row_is_not_used(world, live):
    from notifications.models import MessageTemplateMap
    approve_templates(channels=('sms',), languages=('en',))
    MessageTemplateMap.objects.filter(channel='sms').update(provider_template_id='')
    ev = fee_event(world)
    assert status(ev, 'sms') == [('failed', 'template_not_approved')] and not live.calls


def test_whatsapp_is_sent_with_template_name_and_ordered_variables(world, live):
    approve_templates(channels=('whatsapp',), languages=('en',))
    ev = fee_event(world)
    assert status(ev, 'whatsapp') == [('sent', '')]
    [body] = live.of('whatsapp')
    tpl = body['payload']['template']
    assert tpl['name'] == 'kaksha_fee_due_soon_whatsapp_en' and tpl['language']['code'] == 'en'
    comps = tpl['to_and_components'][0]['components']
    assert [comps[f'body_{i}']['value'] for i in range(1, 5)] == ['School A', 'Aarav', '1000.00', '20 Dec 2026']
    d = deliveries(ev, 'whatsapp').get()
    assert d.provider == 'msg91' and d.provider_message_id == 'wa-1' and d.contact_masked == '******0001'


def test_voice_is_sent_as_tts_script(world, live):
    approve_templates(channels=('voice',), languages=('en',))
    world.guardian(emergency=True, phone=PARENT_PHONE)
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    [body] = live.of('voice')
    assert body['text'].startswith('Hello. This is School A. Aarav was marked absent on 16 Dec 2026')
    assert 'press 1' in body['text'] and body['caller_id'] == '918000000000' and body['language'] == 'en-IN'
    assert body['dlt_template_id'] == 'DLT-child_absent_no_leave-voice-en'


def test_console_and_mock_providers_ignore_approval(world, settings):
    assert settings.NOTIFY_PROVIDER == 'mock'
    ev = fee_event(world)
    assert sent('whatsapp') and status(ev, 'whatsapp') == [('sent', '')]
    MockProvider.reset()
    settings.NOTIFY_PROVIDER = 'console'
    world2_ev = publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()
    assert status(world2_ev, 'whatsapp') == [('sent', '')]


# ------------------------------------------------------------------ language fallback

def set_language(world, parent, lang):
    GuardianNotificationPreference.all_objects.create(organization=world.org, guardian=parent, language=lang)


def test_hindi_falls_back_to_english_when_hindi_is_not_approved(world, live, caplog):
    approve_templates(channels=('whatsapp',), languages=('en',))
    g = world.guardian(phone=PARENT_PHONE)
    set_language(world, g, 'hi')
    with caplog.at_level(logging.WARNING, logger='kaksha.notify'):
        ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
        tick()
    d = deliveries(ev, 'whatsapp').get()
    assert d.status == 'sent' and d.language == 'en'
    assert live.of('whatsapp')[0]['payload']['template']['name'] == 'kaksha_fee_due_soon_whatsapp_en'
    assert 'no approved hi template; using en' in caplog.text


def test_hindi_is_used_once_approved(world, live):
    approve_templates(channels=('whatsapp',), languages=('en', 'hi'))
    g = world.guardian(phone=PARENT_PHONE)
    set_language(world, g, 'hi')
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    d = deliveries(ev, 'whatsapp').get()
    assert d.language == 'hi'
    assert live.of('whatsapp')[0]['payload']['template']['name'] == 'kaksha_fee_due_soon_whatsapp_hi'


def test_regional_default_language_hindi_belt(world, live):
    world.org.state = 'Chhattisgarh'
    world.org.save()
    approve_templates(channels=('whatsapp',), languages=('en', 'hi'))
    ev = fee_event(world)
    assert deliveries(ev, 'whatsapp').get().language == 'hi'


# ------------------------------------------------------------------ test mode (the pilot safety net)

@pytest.mark.parametrize('event,payload', [
    ('child_absent_no_leave', {'date': '2026-12-16'}), ('fee_due_soon', FEE), ('bus_arriving', {'stop': 'X'})])
def test_test_mode_never_sends_to_a_non_whitelisted_number(world, live, event, payload):
    approve_templates()
    world.guardian(emergency=True, phone='9811111111')           # a "real parent", not whitelisted
    ev = publish(event, student=world.student, payload=payload, organization=world.org)
    tick()
    tick(700)
    assert live.calls == []
    ext = deliveries(ev).filter(channel__in=('whatsapp', 'sms', 'voice'))
    assert ext.exists() and {d.status for d in ext} <= {'skipped', 'queued', 'held', 'failed'}
    assert not ext.filter(status__in=('sent', 'delivered')).exists()
    assert 'test_mode_blocked' in {d.error_code for d in ext}


def test_test_mode_off_sends_for_real(world, live, settings):
    settings.NOTIFY_PROVIDER_TEST_MODE = False
    approve_templates(channels=('whatsapp',), languages=('en',))
    world.guardian(phone='9811111111')
    publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    assert live.of('whatsapp')[0]['payload']['template']['to_and_components'][0]['to'] == ['919811111111']


# ------------------------------------------------------------------ provider failures

def test_retriable_failures_are_retried_with_backoff_then_fail(world, live):
    live.fail = {'whatsapp': SEND['server_error']}
    approve_templates(channels=('whatsapp', 'sms'), languages=('en',))
    ev = fee_event(world)
    d = deliveries(ev, 'whatsapp').get()
    assert d.status == 'queued' and d.error_code == 'provider_5xx' and d.send_attempts == 1
    tick(61)
    tick(121)
    d.refresh_from_db()
    assert d.status == 'failed' and d.send_attempts == 3 and d.error_code == 'provider_5xx'


def test_permanent_failure_escalates_to_sms(world, live):
    live.fail = {'whatsapp': SEND['whatsapp_fail_template']}
    approve_templates(channels=('whatsapp', 'sms'), languages=('en',))
    ev = fee_event(world)
    assert status(ev, 'whatsapp') == [('failed', 'template_error')]
    assert status(ev, 'sms') == [('sent', '')]


def test_delivery_rows_and_audit_never_hold_phone_numbers_or_payloads(world, live):
    approve_templates(channels=('whatsapp', 'sms'), languages=('en',))
    ev = fee_event(world)
    tick(700)
    blob = json.dumps([[str(v) for v in d.__dict__.values()] for d in NotificationDelivery.all_objects.all()])
    rows = AuditLog.objects.filter(action__startswith='notify_')
    assert rows.exists()
    audit = json.dumps([str(a.__dict__) for a in rows])
    for secret in (PARENT_PHONE, PARENT_MSISDN, 'Aarav'):
        assert secret not in blob and secret not in audit
    assert 'School A' not in audit
