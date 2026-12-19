"""Twilio adapter on the official SDK: SDK arguments, our safety rules in front of it, error mapping, signed webhooks,
keypad TwiML. The SDK's client is replaced by a recording fake, so nothing here touches the network."""
import json
import logging
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
import requests
from twilio.base.exceptions import TwilioRestException
from twilio.request_validator import RequestValidator

from notifications.hub.adapters import TwilioProvider, get_adapter, twilio_adapter as ta, twilio_config as cfg
from notifications.hub.render import Rendered

TOKEN = 'twilio-token-SECRET-123'
SID = 'ACaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
BASE = 'https://api.kaksha.test'
PHONE = '9876500001'
DELIVERY = SimpleNamespace(id='11111111-1111-1111-1111-111111111111')
URL = '/notifications/hub/webhooks/twilio/'


def rendered(channel, **kw):
    base = dict(channel=channel, language='en', template_key=f'kaksha_fee_due_soon_{channel}', title='',
                body='Fee due: Aarav, Rs 10', provider_template_id='HXabc', mapped=True,
                variables=[('school', 'Sunrise'), ('child', 'Aarav'), ('amount', '10')])
    base.update(kw)
    return Rendered(**base)


def refusal(status, code):
    return TwilioRestException(status, 'https://api.twilio.com/x', msg='provider text with 9876500001', code=code)


class FakeClient:
    """Stands in for twilio.rest.Client. Each item is a result (a status string) or an exception to raise; the last
    item repeats. ``log`` records every create() as (kind, kwargs). Like the real client it has ``messages.create``
    and ``calls.create``."""

    def __init__(self, *items):
        self.items, self.log = list(items or ['queued']), []
        self.messages = SimpleNamespace(create=lambda **kw: self._go('message', kw))
        self.calls = SimpleNamespace(create=lambda **kw: self._go('call', kw))

    def _go(self, kind, kw):
        self.log.append((kind, kw))
        item = self.items[min(len(self.log), len(self.items)) - 1]
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(sid='SMxyz', status=item, error_code=None)


@pytest.fixture
def tw(settings, monkeypatch):
    settings.NOTIFY_PROVIDER = 'twilio'
    settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN = SID, TOKEN
    settings.TWILIO_SMS_FROM, settings.TWILIO_WHATSAPP_FROM = '+12025550100', 'whatsapp:+12025550101'
    settings.TWILIO_VOICE_FROM, settings.TWILIO_WEBHOOK_BASE_URL = '+12025550102', BASE
    settings.NOTIFY_PROVIDER_TEST_MODE, settings.NOTIFY_TEST_NUMBERS = True, [PHONE]
    monkeypatch.setattr(ta, '_sleep', lambda s: None)
    return settings


def use_client(monkeypatch, *items):
    fake = FakeClient(*items)
    made = []
    monkeypatch.setattr(ta, 'make_client', lambda: made.append(1) or fake)
    fake.clients_made = made
    return fake


def test_registered_and_numbers():
    assert isinstance(get_adapter.__globals__['PROVIDERS']['twilio']('sms'), TwilioProvider)
    assert cfg.to_e164('98765 43210') == '+919876543210' and cfg.to_e164('12345') is None
    assert cfg.to_e164('+91 5876543210') is None


def test_the_official_package_is_used_not_our_own_http():
    import inspect
    source = inspect.getsource(ta)
    assert 'requests.post' not in source and 'from twilio' in source


def test_sdk_arguments_for_each_channel():
    sms = cfg.sms_kwargs('+919876500001', 'Hi', sms_from='+12025550100')
    assert sms == {'to': '+919876500001', 'body': 'Hi', 'from_': '+12025550100'}
    svc = cfg.sms_kwargs('+919876500001', 'Hi', messaging_service_sid='MG1', sms_from='+1')
    assert svc['messaging_service_sid'] == 'MG1' and 'from_' not in svc
    wa = cfg.whatsapp_kwargs('+919876500001', 'HX1', ['a', 'b'], whatsapp_from='whatsapp:+12025550101')
    assert wa['to'] == 'whatsapp:+919876500001' and wa['from_'] == 'whatsapp:+12025550101'
    assert wa['content_sid'] == 'HX1' and wa['content_variables'] == '{"1": "a", "2": "b"}'
    assert isinstance(wa['content_variables'], str)                     # the SDK wants a JSON string
    hi = cfg.whatsapp_kwargs('+919876500001', 'HX1', ['नमस्ते'], whatsapp_from='+1')
    assert 'नमस्ते' in json.loads(hi['content_variables'])['1']


def test_voice_twiml_is_built_by_the_sdk_and_escapes_text():
    x = cfg.build_voice_twiml('Fee <due> & "late"', 'hi', f'{BASE}{URL}?kind=gather&lang=hi')
    assert '<Gather' in x and 'numDigits="1"' in x and 'hi-IN' in x
    assert 'Fee &lt;due&gt; &amp;' in x and '<due>' not in x
    assert 'kind=gather&amp;lang=hi' in x
    reply = cfg.build_gather_reply('1', 'en')
    assert '<Hangup' in reply and 'en-IN' in reply


def test_a_reply_to_an_inbound_message_for_the_parent_assistant():
    x = cfg.reply_message('Hello <b> & welcome')
    assert x.startswith('<?xml') and '<Message>' in x and 'Hello &lt;b&gt; &amp; welcome' in x


@pytest.mark.parametrize('status,code,ok_error,retry', [
    (400, 21211, 'invalid_phone', False), (401, 20003, 'auth_failed', False), (429, 20429, 'rate_limited', True),
    (400, 63016, 'window_closed', False), (400, 21610, 'not_opted_in', False), (500, None, 'provider_5xx', True),
    (400, 12345, 'provider_rejected', False), (403, None, 'auth_failed', False),
])
def test_refusals_map_to_our_short_codes(status, code, ok_error, retry):
    p = cfg.parse_rest_error(status, code)
    assert (p.ok, p.error_code, p.retriable) == (False, ok_error, retry)


def test_created_results():
    assert cfg.parse_created('SM1', 'queued').ok and cfg.parse_created('SM1', 'queued').provider_id == 'SM1'
    assert cfg.parse_created('', 'queued').error_code == 'bad_response'
    failed = cfg.parse_created('SM1', 'failed', 30007)
    assert not failed.ok and failed.error_code == 'dlt_error'


def test_send_each_channel_with_the_right_arguments(tw, monkeypatch):
    client = use_client(monkeypatch)
    for ch in ('sms', 'whatsapp', 'voice'):
        r = TwilioProvider(ch).send(DELIVERY, rendered(ch), PHONE)
        assert r.ok and r.provider_id == 'SMxyz', ch
    kinds = [k for k, _ in client.log]
    assert kinds == ['message', 'message', 'call']
    sms, wa, voice = (kw for _, kw in client.log)
    assert sms['body'] == 'Fee due: Aarav, Rs 10' and sms['to'] == '+919876500001'
    assert wa['content_sid'] == 'HXabc' and wa['to'] == 'whatsapp:+919876500001'
    assert voice['twiml'].count('<Say') == 2 and voice['status_callback'] == f'{BASE}{URL}'
    assert voice['status_callback_event'] == ['initiated', 'ringing', 'answered', 'completed']
    assert sms['status_callback'] == f'{BASE}{URL}'


def test_test_mode_blocks_other_numbers_before_a_client_is_even_created(tw, monkeypatch):
    client = use_client(monkeypatch)
    r = TwilioProvider('sms').send(DELIVERY, rendered('sms'), '9876599999')
    assert r.skipped and r.error_code == 'test_mode_blocked' and not client.log and not client.clients_made


def test_unconfigured_missing_template_and_missing_package(tw, monkeypatch, settings):
    client = use_client(monkeypatch)
    assert TwilioProvider('whatsapp').send(DELIVERY, rendered('whatsapp', provider_template_id=''), PHONE
                                           ).error_code == 'no_template'
    settings.TWILIO_AUTH_TOKEN = ''
    assert ta.missing_config('sms') == ['TWILIO_AUTH_TOKEN']
    assert TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE).error_code == 'not_configured'
    settings.TWILIO_WEBHOOK_BASE_URL = ''
    assert 'TWILIO_WEBHOOK_BASE_URL' in ta.missing_config('voice') and not client.log
    settings.TWILIO_AUTH_TOKEN = TOKEN
    monkeypatch.setattr(ta, 'sdk_installed', lambda: False)
    assert ta.missing_config('sms')[0].startswith('twilio package')
    assert TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE).error_code == 'sdk_missing'
    assert not client.log


def test_retry_only_on_5xx_and_timeouts(tw, monkeypatch):
    client = use_client(monkeypatch, refusal(503, None), 'queued')
    assert TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE).ok and len(client.log) == 2
    client = use_client(monkeypatch, refusal(400, 21211), 'queued')
    r = TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE)
    assert not r.ok and r.error_code == 'invalid_phone' and len(client.log) == 1
    client = use_client(monkeypatch, requests.Timeout(), requests.Timeout())
    r = TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE)
    assert r.error_code == 'timeout' and r.retriable and len(client.log) == 2
    client = use_client(monkeypatch, requests.ConnectionError())
    assert TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE).error_code == 'connection_error'


def test_an_unexpected_crash_is_reported_and_not_retried(tw, monkeypatch):
    client = use_client(monkeypatch, RuntimeError('boom 9876500001'))
    r = TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE)
    assert r.error_code == 'http_error' and not r.retriable and len(client.log) == 1


def test_secrets_numbers_and_text_never_reach_the_logs(tw, monkeypatch, caplog):
    use_client(monkeypatch, refusal(400, 21211))
    with caplog.at_level(logging.DEBUG):
        TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE)
    assert TOKEN not in caplog.text and '9876500001' not in caplog.text and 'Aarav' not in caplog.text
    assert 'provider text' not in caplog.text                        # the package's own error text is dropped


def test_the_real_client_is_built_with_a_quiet_http_logger_and_our_timeout(tw, settings):
    settings.TWILIO_HTTP_TIMEOUT = 7
    client = ta.make_client()
    http = client.http_client
    assert http.logger.getEffectiveLevel() >= logging.WARNING        # request bodies are only printed at DEBUG
    assert http.timeout == 7
    assert client.username == SID


# ------------------------------------------------------------------ webhooks


def signed(client, params, query='', token=TOKEN, base=BASE, sig=None):
    url = f'{base}{URL}{query}'
    header = sig if sig is not None else cfg.signature(token, url, params)
    return client.post(f'{URL}{query}', urlencode(params), content_type='application/x-www-form-urlencoded',
                       HTTP_X_TWILIO_SIGNATURE=header)


def test_signature_matches_twilios_published_example_and_the_sdk_validator():
    url = 'https://mycompany.com/myapp.php?foo=1&bar=2'
    params = {'CallSid': 'CA1234567890ABCDE', 'Caller': '+14158675310', 'Digits': '1234', 'From': '+14158675310',
              'To': '+18005551212'}
    assert cfg.signature('12345', url, params) == 'GvWf1cFY/Q7PnoempGyD5oXAezc='
    assert cfg.valid_signature('12345', url, params, 'GvWf1cFY/Q7PnoempGyD5oXAezc=') is True
    assert RequestValidator('12345').validate(url, params, 'GvWf1cFY/Q7PnoempGyD5oXAezc=') is True
    assert cfg.valid_signature('12345', url, params, 'wrong') is False
    assert cfg.valid_signature('', url, params, 'GvWf1cFY/Q7PnoempGyD5oXAezc=') is False


@pytest.mark.django_db
def test_webhook_rejects_bad_or_missing_signature(tw, client):
    p = {'MessageSid': 'SM1', 'MessageStatus': 'delivered'}
    assert signed(client, p, sig='nope').status_code == 403
    assert client.post(URL, urlencode(p), content_type='application/x-www-form-urlencoded').status_code == 403
    assert signed(client, p, token='other').status_code == 403
    tw.TWILIO_AUTH_TOKEN = ''
    assert signed(client, p).status_code == 403            # never open when unconfigured
    tw.TWILIO_AUTH_TOKEN, tw.TWILIO_WEBHOOK_BASE_URL = TOKEN, ''
    assert signed(client, p).status_code == 403


@pytest.mark.django_db
def test_webhook_accepts_signed_status(tw, client):
    assert signed(client, {'MessageSid': 'SM-unknown', 'MessageStatus': 'delivered'}).status_code == 200


def test_parse_message_and_call_updates():
    p = cfg.parse_webhook({'MessageSid': 'SM1', 'MessageStatus': 'read', 'From': 'whatsapp:+1', 'To': 'whatsapp:+91'})
    assert p == [dict(channel='whatsapp', provider_id='SM1', status='read', error_code='', kind='status', phone='',
                      duration_seconds=0, digit='')]
    f = cfg.parse_webhook({'MessageSid': 'SM2', 'MessageStatus': 'undelivered', 'ErrorCode': '30007'})
    assert f[0]['status'] == 'failed' and f[0]['error_code'] == 'dlt_error' and f[0]['channel'] == 'sms'
    w = cfg.parse_webhook({'MessageSid': 'SM3', 'MessageStatus': 'failed', 'ErrorCode': '63016', 'To': 'whatsapp:+91'})
    assert w[0]['error_code'] == 'wa_63016'
    stop = cfg.parse_webhook({'MessageSid': 'SM4', 'From': 'whatsapp:+919876500001', 'Body': ' STOP '})
    assert stop[0]['kind'] == 'optout' and stop[0]['phone'] == '919876500001' and stop[0]['channel'] == 'whatsapp'
    assert cfg.parse_webhook({'MessageSid': 'SM5', 'From': '+91', 'Body': 'hello there'}) == []
    done = cfg.parse_webhook({'CallSid': 'CA1', 'CallStatus': 'completed', 'CallDuration': '47'})
    assert done[0]['status'] == 'delivered' and done[0]['duration_seconds'] == 47
    busy = cfg.parse_webhook({'CallSid': 'CA2', 'CallStatus': 'no-answer'})
    assert busy[0]['status'] == 'failed' and busy[0]['error_code'] == 'no_answer'
    assert cfg.parse_webhook({'CallSid': 'CA3', 'Digits': '1'})[0]['digit'] == '1'
    assert cfg.parse_webhook({'CallSid': 'CA4', 'Digits': '9x'})[0]['digit'] == '9'
    assert cfg.parse_webhook({'Unrelated': '1'}) == []


@pytest.mark.django_db
def test_gather_answer_is_twiml_for_the_caller(tw, client):
    r = signed(client, {'CallSid': 'CA-x', 'Digits': '1'}, query='?kind=gather&lang=hi')
    assert r.status_code == 200 and r['Content-Type'].startswith('text/xml')
    assert b'<Hangup' in r.content and 'hi-IN'.encode() in r.content
    s = signed(client, {'CallSid': 'CA-x', 'CallStatus': 'completed'})
    assert s.status_code == 200 and s['Content-Type'].startswith('application/json')


@pytest.mark.django_db
def test_health_endpoint_reports_twilio(tw, make_client, org_a):
    admin = make_client(org_a, 'school_admin')
    r = admin.get('/notifications/hub/health/')
    assert r.status_code == 200
    body = r.json()
    assert body['provider'] == 'twilio' and body['test_mode'] and body['webhook_secret_configured']
    assert all(v['ready'] for v in body['channels_ready'].values())
    assert TOKEN not in str(body)


def test_every_argument_we_send_exists_in_the_real_sdk_methods():
    """Binds our keyword arguments to the SDK's own method signatures: a misspelt or invented argument fails here."""
    import inspect

    from twilio.rest.api.v2010.account.call import CallList
    from twilio.rest.api.v2010.account.message import MessageList
    cases = [
        (MessageList.create, cfg.sms_kwargs('+919876500001', 'x', sms_from='+12025550100', status_callback=BASE)),
        (MessageList.create, cfg.sms_kwargs('+919876500001', 'x', messaging_service_sid='MG1', status_callback=BASE)),
        (MessageList.create, cfg.whatsapp_kwargs('+919876500001', 'HX1', ['a'], whatsapp_from='+1', status_callback=BASE)),
        (CallList.create, cfg.voice_kwargs('+919876500001', cfg.build_voice_twiml('x', 'en', BASE), voice_from='+1',
                                           status_callback=BASE)),
    ]
    for method, kwargs in cases:
        inspect.signature(method).bind(None, **kwargs)           # raises TypeError on an unknown argument


def test_the_real_client_has_the_two_calls_we_use(tw):
    client = ta.make_client()
    assert callable(client.messages.create) and callable(client.calls.create)
