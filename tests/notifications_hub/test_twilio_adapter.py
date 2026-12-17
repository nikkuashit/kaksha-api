"""Twilio adapter: pure builders/parsers, HTTP layer, test mode, secrets, signed webhooks, keypad TwiML."""
import logging
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
import requests

from notifications.hub.adapters import TwilioProvider, get_adapter, twilio, twilio_config as cfg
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


class Resp:
    def __init__(self, status, body):
        self.status_code, self._b = status, body

    def json(self):
        if isinstance(self._b, (dict, list)):
            return self._b
        raise ValueError


class Http:
    def __init__(self, *items):
        self.items, self.calls = list(items), []

    def __call__(self, url, data=None, auth=None, timeout=None):
        self.calls.append({'url': url, 'data': data, 'auth': auth, 'timeout': timeout})
        item = self.items[min(len(self.calls), len(self.items)) - 1]
        if isinstance(item, Exception):
            raise item
        return Resp(*item)


OK = (201, {'sid': 'SMxyz', 'status': 'queued'})


@pytest.fixture
def tw(settings, monkeypatch):
    settings.NOTIFY_PROVIDER = 'twilio'
    settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN = SID, TOKEN
    settings.TWILIO_SMS_FROM, settings.TWILIO_WHATSAPP_FROM = '+12025550100', 'whatsapp:+12025550101'
    settings.TWILIO_VOICE_FROM, settings.TWILIO_WEBHOOK_BASE_URL = '+12025550102', BASE
    settings.NOTIFY_PROVIDER_TEST_MODE, settings.NOTIFY_TEST_NUMBERS = True, [PHONE]
    monkeypatch.setattr(twilio, '_sleep', lambda s: None)
    return settings


def use_http(monkeypatch, *items):
    fake = Http(*items)
    monkeypatch.setattr(twilio.requests, 'post', fake)
    return fake


def test_registered_and_numbers():
    assert isinstance(get_adapter.__globals__['PROVIDERS']['twilio']('sms'), TwilioProvider)
    assert cfg.to_e164('98765 43210') == '+919876543210' and cfg.to_e164('12345') is None
    assert cfg.to_e164('+91 5876543210') is None


def test_request_shapes_and_secrets_hidden():
    sms = cfg.build_sms_request('+919876500001', 'Hi', account_sid=SID, auth_token=TOKEN, sms_from='+12025550100')
    assert sms.form == {'To': '+919876500001', 'Body': 'Hi', 'From': '+12025550100'}
    svc = cfg.build_sms_request('+919876500001', 'Hi', account_sid=SID, auth_token=TOKEN,
                                messaging_service_sid='MG1', sms_from='+1')
    assert svc.form['MessagingServiceSid'] == 'MG1' and 'From' not in svc.form
    wa = cfg.build_whatsapp_request('+919876500001', 'HX1', ['a', 'b'], account_sid=SID, auth_token=TOKEN,
                                    whatsapp_from='whatsapp:+12025550101')
    assert wa.form['To'] == 'whatsapp:+919876500001' and wa.form['From'] == 'whatsapp:+12025550101'
    assert wa.form['ContentSid'] == 'HX1' and wa.form['ContentVariables'] == '{"1": "a", "2": "b"}'
    assert sms.url.endswith(f'/{SID}/Messages.json')
    assert TOKEN not in repr(sms) and '9876500001' not in repr(sms)


def test_voice_twiml_escapes_and_has_gather():
    x = cfg.build_voice_twiml('Fee <due> & "late"', 'hi', f'{BASE}{URL}?kind=gather&lang=hi')
    assert '<Gather numDigits="1"' in x and 'hi-IN' in x
    assert 'Fee &lt;due&gt; &amp; "late"' in x and 'kind=gather&amp;lang=hi' in x
    assert cfg.build_gather_reply('1', 'en').endswith('<Hangup/></Response>')


@pytest.mark.parametrize('status,body,ok,code,retry', [
    (201, {'sid': 'SM1', 'status': 'queued'}, True, '', False),
    (400, {'code': 21211, 'message': 'The To number +1 is not valid'}, False, 'invalid_phone', False),
    (401, {'code': 20003}, False, 'auth_failed', False),
    (429, {'code': 20429}, False, 'rate_limited', True),
    (400, {'code': 63016}, False, 'window_closed', False),
    (400, {'code': 21610}, False, 'not_opted_in', False),
    (500, {}, False, 'provider_5xx', True),
    (200, 'html', False, 'bad_response', False),
])
def test_parse_send_response(status, body, ok, code, retry):
    p = cfg.parse_send_response(status, body)
    assert (p.ok, p.error_code, p.retriable) == (ok, code, retry)
    if ok:
        assert p.provider_id == 'SM1'


def test_send_each_channel(tw, monkeypatch):
    http = use_http(monkeypatch, OK)
    for ch in ('sms', 'whatsapp', 'voice'):
        r = TwilioProvider(ch).send(DELIVERY, rendered(ch), PHONE)
        assert r.ok and r.provider_id == 'SMxyz'
    sms, wa, voice = (c['data'] for c in http.calls)
    assert sms['Body'] == 'Fee due: Aarav, Rs 10' and wa['ContentSid'] == 'HXabc'
    assert 'Twiml' in voice and voice['StatusCallback'] == f'{BASE}{URL}'
    assert http.calls[0]['auth'] == (SID, TOKEN) and http.calls[0]['timeout'] == (5, 15)
    assert '/Calls.json' in http.calls[2]['url']


def test_test_mode_blocks_other_numbers_before_any_request(tw, monkeypatch):
    http = use_http(monkeypatch, OK)
    r = TwilioProvider('sms').send(DELIVERY, rendered('sms'), '9876599999')
    assert r.skipped and r.error_code == 'test_mode_blocked' and not http.calls


def test_unconfigured_and_missing_template(tw, monkeypatch, settings):
    http = use_http(monkeypatch, OK)
    assert TwilioProvider('whatsapp').send(DELIVERY, rendered('whatsapp', provider_template_id=''), PHONE
                                           ).error_code == 'no_template'
    settings.TWILIO_AUTH_TOKEN = ''
    assert twilio.missing_config('sms') == ['TWILIO_AUTH_TOKEN']
    assert TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE).error_code == 'not_configured'
    settings.TWILIO_WEBHOOK_BASE_URL = ''
    assert 'TWILIO_WEBHOOK_BASE_URL' in twilio.missing_config('voice') and not http.calls


def test_retry_only_on_5xx_and_timeouts(tw, monkeypatch):
    http = use_http(monkeypatch, (503, {}), OK)
    assert TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE).ok and len(http.calls) == 2
    http = use_http(monkeypatch, (400, {'code': 21211}), OK)
    assert not TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE).ok and len(http.calls) == 1
    http = use_http(monkeypatch, requests.Timeout(), requests.Timeout())
    r = TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE)
    assert r.error_code == 'timeout' and r.retriable and len(http.calls) == 2


def test_secrets_not_logged(tw, monkeypatch, caplog):
    use_http(monkeypatch, (400, {'code': 21211, 'message': 'bad number 9876500001'}))
    with caplog.at_level(logging.DEBUG):
        TwilioProvider('sms').send(DELIVERY, rendered('sms'), PHONE)
    assert TOKEN not in caplog.text and '9876500001' not in caplog.text and 'Aarav' not in caplog.text


# ------------------------------------------------------------------ webhooks


def signed(client, params, query='', token=TOKEN, base=BASE, sig=None):
    url = f'{base}{URL}{query}'
    header = sig if sig is not None else cfg.signature(token, url, params)
    return client.post(f'{URL}{query}', urlencode(params), content_type='application/x-www-form-urlencoded',
                       HTTP_X_TWILIO_SIGNATURE=header)


def test_signature_known_vector():
    # Twilio's documented example
    url = 'https://mycompany.com/myapp.php?foo=1&bar=2'
    params = {'CallSid': 'CA1234567890ABCDE', 'Caller': '+14158675310', 'Digits': '1234', 'From': '+14158675310',
              'To': '+18005551212'}
    assert cfg.signature('12345', url, params) == 'GvWf1cFY/Q7PnoempGyD5oXAezc='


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
    w = cfg.parse_webhook({'MessageSid': 'SM3', 'MessageStatus': 'failed', 'ErrorCode': '63016',
                           'To': 'whatsapp:+91'})
    assert w[0]['error_code'] == 'wa_63016'
    stop = cfg.parse_webhook({'MessageSid': 'SM4', 'From': 'whatsapp:+919876500001', 'Body': ' STOP '})
    assert stop[0]['kind'] == 'optout' and stop[0]['phone'] == '919876500001' and stop[0]['channel'] == 'whatsapp'
    assert cfg.parse_webhook({'MessageSid': 'SM5', 'From': '+91', 'Body': 'hello there'}) == []
    done = cfg.parse_webhook({'CallSid': 'CA1', 'CallStatus': 'completed', 'CallDuration': '47'})
    assert done[0]['status'] == 'delivered' and done[0]['duration_seconds'] == 47
    busy = cfg.parse_webhook({'CallSid': 'CA2', 'CallStatus': 'no-answer'})
    assert busy[0]['status'] == 'failed' and busy[0]['error_code'] == 'no_answer'
    key = cfg.parse_webhook({'CallSid': 'CA3', 'Digits': '1'})
    assert key[0]['digit'] == '1'
    assert cfg.parse_webhook({'CallSid': 'CA4', 'Digits': '9x'})[0]['digit'] == '9'
    assert cfg.parse_webhook({'Unrelated': '1'}) == []


@pytest.mark.django_db
def test_gather_answer_is_twiml_for_the_caller(tw, client):
    r = signed(client, {'CallSid': 'CA-x', 'Digits': '1'}, query='?kind=gather&lang=hi')
    assert r.status_code == 200 and r['Content-Type'].startswith('text/xml')
    assert b'<Hangup/>' in r.content and 'hi-IN'.encode() in r.content
    # a normal status callback still answers JSON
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
