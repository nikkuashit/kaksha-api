"""manage.py send_test_notification: setup report, the safety rules in front of a send, and a send through a fake
Twilio client. Nothing here touches the network."""
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from notifications.hub import templatemap
from notifications.hub.adapters import twilio_adapter as ta
from notifications.models_hub import MessageTemplateMap
from tests.notifications_hub.test_twilio_adapter import BASE, PHONE, SID, TOKEN, FakeClient, refusal

pytestmark = pytest.mark.django_db


@pytest.fixture
def tw(settings, monkeypatch):
    settings.NOTIFY_PROVIDER = 'twilio'
    settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN = SID, TOKEN
    settings.TWILIO_SMS_FROM, settings.TWILIO_WHATSAPP_FROM = '+12025550100', '+12025550101'
    settings.TWILIO_VOICE_FROM, settings.TWILIO_WEBHOOK_BASE_URL = '+12025550102', BASE
    settings.NOTIFY_PROVIDER_TEST_MODE, settings.NOTIFY_TEST_NUMBERS = True, [PHONE]
    monkeypatch.setattr(ta, '_sleep', lambda s: None)
    return settings


def client(monkeypatch, *items):
    fake = FakeClient(*items)
    monkeypatch.setattr(ta, 'make_client', lambda: fake)
    return fake


def run(*args):
    out = StringIO()
    call_command('send_test_notification', *args, stdout=out)
    return out.getvalue()


def approve_bus_arriving_whatsapp():
    templatemap.sync_from_catalog()
    MessageTemplateMap.objects.filter(event_type='bus_arriving', channel='whatsapp', language='en').update(
        approval_status='approved', provider_template_id='HXabc123')


def test_check_only_lists_each_channel_and_never_prints_secrets(tw):
    out = run('--check-only')
    assert 'provider: twilio' in out and 'TEST' in out
    for ch in ('voice', 'whatsapp', 'sms'):
        assert ch in out
    assert out.count('ready') >= 3 and BASE in out
    assert TOKEN not in out and SID not in out


def test_check_only_names_what_is_missing_without_values(tw):
    tw.TWILIO_VOICE_FROM = ''
    out = run('--check-only')
    assert 'missing: TWILIO_VOICE_FROM' in out


def test_a_console_provider_is_refused_with_the_fix(settings):
    settings.NOTIFY_PROVIDER = 'console'
    with pytest.raises(CommandError, match='NOTIFY_PROVIDER=twilio'):
        run('--check-only')


def test_a_channel_and_a_phone_are_needed_to_send(tw):
    with pytest.raises(CommandError, match='channel and a phone'):
        run()


def test_a_voice_test_is_sent_to_an_allowed_number(tw, monkeypatch):
    fake = client(monkeypatch, 'queued')
    out = run('voice', '+91' + PHONE)
    assert 'Accepted by the provider' in out and 'SMxyz' in out
    assert [k for k, _ in fake.log] == ['call']
    assert TOKEN not in out


def test_test_mode_blocks_other_numbers_and_sends_nothing(tw, monkeypatch):
    fake = client(monkeypatch, 'queued')
    with pytest.raises(CommandError, match='NOTIFY_TEST_NUMBERS'):
        run('voice', '+919123456780')
    assert fake.log == []


def test_a_channel_with_missing_settings_is_not_attempted(tw, monkeypatch):
    tw.TWILIO_VOICE_FROM = ''
    fake = client(monkeypatch, 'queued')
    with pytest.raises(CommandError, match='TWILIO_VOICE_FROM'):
        run('voice', '+91' + PHONE)
    assert fake.log == []


def test_whatsapp_needs_an_approved_template(tw, monkeypatch):
    client(monkeypatch, 'queued')
    with pytest.raises(CommandError, match='approved'):
        run('whatsapp', '+91' + PHONE)


def test_whatsapp_is_sent_once_the_template_is_approved(tw, monkeypatch):
    approve_bus_arriving_whatsapp()
    fake = client(monkeypatch, 'queued')
    out = run('whatsapp', '+91' + PHONE)
    assert 'Accepted by the provider' in out
    kind, kwargs = fake.log[0]
    assert kind == 'message' and kwargs['content_sid'] == 'HXabc123'


def test_a_refusal_from_the_provider_is_reported_with_its_code(tw, monkeypatch):
    client(monkeypatch, refusal(400, 21608))
    with pytest.raises(CommandError, match='Not sent'):
        run('voice', '+91' + PHONE)
