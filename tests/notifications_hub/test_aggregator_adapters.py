"""MSG91 adapter: pure request builders / parsers against recorded fixtures, the HTTP layer, test mode, secrets."""
import logging
from decimal import Decimal
from types import SimpleNamespace

import pytest
import requests

from notifications.hub.adapters import Msg91Provider, aggregator, get_adapter, msg91_config as cfg
from notifications.hub.render import Rendered
from tests.notifications_hub.msg91_helpers import (
    KEY, PARENT_MSISDN, PARENT_PHONE, FakeHTTP, configure_msg91, fixture,
)

SEND = fixture('msg91_send_responses.json')
HOOKS = fixture('msg91_webhooks.json')
DELIVERY = SimpleNamespace(id='11111111-1111-1111-1111-111111111111')


def rendered(channel, **kw):
    base = dict(channel=channel, language='en', template_key=f'kaksha_fee_due_soon_{channel}', title='', body='Hello',
                variables=[('school', 'Sunrise'), ('child', 'Aarav'), ('amount', '10')], mapped=True)
    base.update(kw)
    return Rendered(**base)


@pytest.fixture
def msg91(settings, monkeypatch):
    configure_msg91(settings)
    monkeypatch.setattr(aggregator, '_sleep', lambda s: None)
    return settings


def use_http(monkeypatch, *items):
    fake = FakeHTTP(*items)
    monkeypatch.setattr(aggregator.requests, 'post', fake)
    return fake


# ------------------------------------------------------------------ pure builders

def test_to_msisdn_variants():
    for raw in ('9876543210', '+91 98765 43210', '09876543210', '919876543210', '+91-9876543210'):
        assert cfg.to_msisdn(raw) == '919876543210'
    for bad in ('', None, '12345', '5876543210', '98765432101234', 'abc'):
        assert cfg.to_msisdn(bad) is None


def test_sms_request_shape_and_secrets_hidden_from_repr():
    r = cfg.build_sms_request('919876543210', 'TPL1', ['Sunrise', 'Aarav'], auth_key=KEY, sender_id='KAKSHA')
    assert r.url == cfg.SMS_FLOW_URL and r.method == 'POST'
    assert r.headers[cfg.AUTH_HEADER] == KEY
    assert r.json == {'template_id': 'TPL1', 'sender': 'KAKSHA', 'short_url': '0',
                      'recipients': [{'mobiles': '919876543210', 'VAR1': 'Sunrise', 'VAR2': 'Aarav'}]}
    assert KEY not in repr(r) and '919876543210' not in repr(r)


def test_whatsapp_request_shape():
    r = cfg.build_whatsapp_request('919876543210', 'kaksha_x_whatsapp_hi', 'hi', ['A', 'B'], auth_key=KEY,
                                   integrated_number='919800000000')
    body = r.json
    assert r.url == cfg.WHATSAPP_BULK_URL and body['integrated_number'] == '919800000000'
    tpl = body['payload']['template']
    assert tpl['name'] == 'kaksha_x_whatsapp_hi' and tpl['language']['code'] == 'hi'
    comp = tpl['to_and_components'][0]
    assert comp['to'] == ['919876543210']
    assert comp['components'] == {'body_1': {'type': 'text', 'value': 'A'}, 'body_2': {'type': 'text', 'value': 'B'}}


def test_voice_request_shape_languages():
    r = cfg.build_voice_request('919876543210', 'Hello press 1', 'hi', auth_key=KEY, caller_id='918000000000',
                                dlt_entity_id='E1', dlt_template_id='T1')
    assert r.url == cfg.VOICE_CALL_URL and r.json['to'] == ['919876543210']
    assert r.json['language'] == 'hi-IN' and r.json['text'] == 'Hello press 1' and r.json['dtmf']['max_digits'] == 1
    assert cfg.build_voice_request('919876543210', 'x', 'xx', auth_key=KEY, caller_id='c').json['language'] == 'en-IN'


# ------------------------------------------------------------------ response parsing (recorded fixtures)

@pytest.mark.parametrize('name,ok,code,retriable', [
    ('sms_success', True, '', False),
    ('sms_auth_failed', False, 'auth_failed', False),
    ('sms_no_balance', False, 'no_balance', False),
    ('sms_template_error', False, 'template_error', False),
    ('sms_dnd', False, 'dnd_blocked', False),
    ('sms_invalid_number', False, 'invalid_phone', False),
    ('rate_limited', False, 'rate_limited', True),
    ('server_error', False, 'provider_5xx', True),
    ('server_error_html', False, 'provider_5xx', True),
    ('whatsapp_success', True, '', False),
    ('whatsapp_fail_template', False, 'template_error', False),
    ('whatsapp_fail_window', False, 'window_closed', False),
    ('voice_success', True, '', False),
    ('voice_fail', False, 'provider_rejected', False),
    ('not_json', False, 'bad_response', False),
])
def test_parse_send_response(name, ok, code, retriable):
    item = SEND[name]
    p = cfg.parse_send_response(item['status'], item['body'])
    assert (p.ok, p.error_code, p.retriable) == (ok, code, retriable)


def test_parse_send_response_provider_ids():
    assert cfg.parse_send_response(**{'status_code': 200, 'body': SEND['sms_success']['body']}).provider_id == \
        '3466716d4e30313331393038'
    assert cfg.parse_send_response(200, SEND['whatsapp_success']['body']).provider_id == 'wa-req-7f3a'
    assert cfg.parse_send_response(200, SEND['voice_success']['body']).provider_id == 'call-9981'
    p = cfg.parse_send_response(200, SEND['success_without_id']['body'])
    assert p.ok and p.provider_id == ''        # accepted but nothing to correlate: never re-sent


def test_error_mapping_never_carries_provider_text():
    p = cfg.parse_send_response(200, {'type': 'error', 'message': 'Number 919876543210 blocked for acct X'})
    assert p.error_code == 'provider_rejected' and '9198' not in p.error_code


# ------------------------------------------------------------------ webhook parsing (recorded fixtures)

def parse(name):
    return cfg.parse_webhook(HOOKS[name])


def test_parse_sms_dlr():
    [u] = parse('sms_delivered')
    assert (u['channel'], u['provider_id'], u['status'], u['error_code']) == ('sms', 'sms-req-1', 'delivered', '')
    assert u['phone'] == ''                                   # numbers are never kept from receipts
    [u] = parse('sms_failed_dnd')
    assert u['status'] == 'failed' and u['error_code'] == 'dnd_blocked'
    [u] = parse('sms_failed_text')
    assert u['status'] == 'failed' and u['error_code'] == 'sms_failed'


def test_parse_whatsapp_statuses_and_stop():
    assert [parse(n)[0]['status'] for n in ('whatsapp_sent', 'whatsapp_delivered', 'whatsapp_read')] == \
        ['sent', 'delivered', 'read']
    [u] = parse('whatsapp_failed')
    assert u['status'] == 'failed' and u['error_code'] == 'wa_131026'
    [u] = parse('whatsapp_stop')
    assert u['kind'] == 'optout' and u['phone'] == '919876543210'
    assert parse('whatsapp_inbound_other') == []


def test_parse_voice_reports():
    [u] = parse('voice_answered_press1')
    assert (u['status'], u['duration_seconds'], u['digit'], u['provider_id']) == ('delivered', 37, '1', 'call-1')
    [u] = parse('voice_answered_press2')
    assert u['digit'] == '2' and u['duration_seconds'] == 75
    [u] = parse('voice_no_answer')
    assert u['status'] == 'failed' and u['error_code'] == 'no_answer'


def test_parse_batches_and_unknown_shapes():
    assert [u['status'] for u in parse('batch')] == ['sent', 'delivered']
    assert parse('unknown_shape') == [] and cfg.parse_webhook(None) == [] and cfg.parse_webhook('x') == []


# ------------------------------------------------------------------ the adapter (HTTP layer)

def test_registered_and_selected_by_setting(settings):
    settings.NOTIFY_PROVIDER = 'msg91'
    a = get_adapter('sms')
    assert isinstance(a, Msg91Provider) and a.name == 'msg91' and a.requires_approved_template


def test_sms_send_success(msg91, monkeypatch):
    http = use_http(monkeypatch, SEND['sms_success'])
    r = Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='TPL-SMS'), PARENT_PHONE)
    assert r.ok and r.provider_id == '3466716d4e30313331393038'
    [call] = http.calls
    assert call['url'] == cfg.SMS_FLOW_URL and call['headers']['authkey'] == KEY
    assert call['timeout'] == (aggregator.CONNECT_TIMEOUT, 15)
    assert call['json']['template_id'] == 'TPL-SMS'
    assert call['json']['recipients'][0] == {'mobiles': PARENT_MSISDN, 'VAR1': 'Sunrise', 'VAR2': 'Aarav',
                                             'VAR3': '10'}


def test_whatsapp_and_voice_send(msg91, monkeypatch):
    http = use_http(monkeypatch, SEND['whatsapp_success'], SEND['voice_success'])
    wa = Msg91Provider('whatsapp').send(DELIVERY, rendered('whatsapp', provider_template_name='kaksha_t_en'), PARENT_PHONE)
    assert wa.ok and wa.provider_id == 'wa-req-7f3a'
    assert http.calls[0]['json']['integrated_number'] == '919800000000'
    vo = Msg91Provider('voice').send(DELIVERY, rendered('voice', body='Hello. Press 1.', dlt_template_id='D1'),
                                     PARENT_PHONE)
    assert vo.ok and vo.provider_id == 'call-9981'
    assert http.calls[1]['json']['caller_id'] == '918000000000' and http.calls[1]['json']['text'] == 'Hello. Press 1.'


def test_missing_template_data_is_not_sent(msg91, monkeypatch):
    http = use_http(monkeypatch, SEND['sms_success'])
    assert Msg91Provider('sms').send(DELIVERY, rendered('sms'), PARENT_PHONE).error_code == 'no_template'
    assert Msg91Provider('whatsapp').send(DELIVERY, rendered('whatsapp'), PARENT_PHONE).error_code == 'no_template'
    assert Msg91Provider('voice').send(DELIVERY, rendered('voice', body=''), PARENT_PHONE).error_code == 'no_template'
    assert not http.calls


def test_invalid_phone_never_calls_the_provider(msg91, monkeypatch):
    http = use_http(monkeypatch, SEND['sms_success'])
    r = Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), '12345')
    assert not r.ok and r.error_code == 'invalid_phone' and not r.retriable and not http.calls


def test_not_configured_names_missing_settings_only(msg91, monkeypatch, settings, caplog):
    settings.MSG91_AUTH_KEY = ''
    http = use_http(monkeypatch, SEND['sms_success'])
    with caplog.at_level(logging.DEBUG):
        r = Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), PARENT_PHONE)
    assert r.error_code == 'not_configured' and not http.calls
    assert 'MSG91_AUTH_KEY' in caplog.text
    settings.MSG91_AUTH_KEY = KEY
    settings.MSG91_WHATSAPP_NUMBER = ''
    assert aggregator.missing_config('whatsapp') == ['MSG91_WHATSAPP_NUMBER']
    assert aggregator.missing_config('sms') == []


def test_retries_5xx_then_succeeds(msg91, monkeypatch):
    http = use_http(monkeypatch, SEND['server_error'], SEND['sms_success'])
    r = Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), PARENT_PHONE)
    assert r.ok and len(http.calls) == 2


def test_persistent_5xx_is_retriable_for_the_engine(msg91, monkeypatch):
    http = use_http(monkeypatch, SEND['server_error'])
    r = Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), PARENT_PHONE)
    assert not r.ok and r.retriable and r.error_code == 'provider_5xx' and len(http.calls) == 2


@pytest.mark.parametrize('exc,code', [(requests.Timeout(), 'timeout'), (requests.ConnectionError(), 'connection_error')])
def test_timeouts_and_connection_errors_are_retriable(msg91, monkeypatch, exc, code):
    http = use_http(monkeypatch, exc)
    r = Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), PARENT_PHONE)
    assert not r.ok and r.retriable and r.error_code == code and len(http.calls) == 2


def test_other_request_errors_are_not_retried(msg91, monkeypatch):
    http = use_http(monkeypatch, requests.exceptions.InvalidURL())
    r = Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), PARENT_PHONE)
    assert not r.ok and not r.retriable and len(http.calls) == 1


@pytest.mark.parametrize('name,code,retriable,calls', [
    ('sms_auth_failed', 'auth_failed', False, 1), ('rate_limited', 'rate_limited', True, 1),
    ('sms_template_error', 'template_error', False, 1)])
def test_client_errors_are_never_retried_in_request(msg91, monkeypatch, name, code, retriable, calls):
    http = use_http(monkeypatch, SEND[name])
    r = Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), PARENT_PHONE)
    assert (r.error_code, r.retriable, len(http.calls)) == (code, retriable, calls)


def test_attempts_setting_is_respected(msg91, monkeypatch, settings):
    settings.MSG91_HTTP_MAX_ATTEMPTS = 3
    http = use_http(monkeypatch, SEND['server_error'])
    Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), PARENT_PHONE)
    assert len(http.calls) == 3


# ------------------------------------------------------------------ test mode

def test_test_mode_blocks_every_non_whitelisted_number(msg91, monkeypatch, caplog):
    http = use_http(monkeypatch, SEND['sms_success'])
    with caplog.at_level(logging.DEBUG):
        r = Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), '9811111111')
    assert not r.ok and r.skipped and r.error_code == 'test_mode_blocked' and not http.calls
    assert '9811111111' not in caplog.text and '919811111111' not in caplog.text
    assert 'not in NOTIFY_TEST_NUMBERS' in caplog.text


def test_test_mode_with_empty_whitelist_sends_nothing(msg91, monkeypatch, settings):
    settings.NOTIFY_TEST_NUMBERS = []
    http = use_http(monkeypatch, SEND['sms_success'])
    for ch in ('sms', 'whatsapp', 'voice'):
        r = Msg91Provider(ch).send(DELIVERY, rendered(ch, provider_template_id='T', provider_template_name='n'),
                                   PARENT_PHONE)
        assert r.skipped and r.error_code == 'test_mode_blocked'
    assert not http.calls


def test_test_mode_whitelist_is_normalised(msg91, monkeypatch, settings):
    settings.NOTIFY_TEST_NUMBERS = ['+91 98765 00001']
    http = use_http(monkeypatch, SEND['sms_success'])
    assert Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), '09876500001').ok
    assert len(http.calls) == 1


def test_test_mode_defaults_to_on_when_unset(settings):
    del settings.NOTIFY_PROVIDER_TEST_MODE
    assert aggregator.is_test_mode() is True


def test_live_mode_sends_to_anyone(msg91, monkeypatch, settings):
    settings.NOTIFY_PROVIDER_TEST_MODE = False
    http = use_http(monkeypatch, SEND['sms_success'])
    assert Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), '9811111111').ok
    assert http.calls[0]['json']['recipients'][0]['mobiles'] == '919811111111'


# ------------------------------------------------------------------ cost, logging

def test_estimate_cost_from_settings(settings):
    settings.NOTIFY_COST_WHATSAPP, settings.NOTIFY_COST_SMS, settings.NOTIFY_COST_VOICE_PER_MIN = '0.5', '0.3', '2.5'
    a = Msg91Provider('sms')
    assert a.estimate_cost('whatsapp') == Decimal('0.5') and a.estimate_cost('sms') == Decimal('0.3')
    assert a.estimate_cost('voice') == Decimal('2.5') and a.estimate_cost('push') == Decimal('0')
    settings.NOTIFY_COST_SMS = 'garbage'
    assert a.estimate_cost('sms') == Decimal('0.20')


def test_no_key_phone_or_body_in_logs_on_failures(msg91, monkeypatch, caplog):
    use_http(monkeypatch, SEND['sms_auth_failed'])
    with caplog.at_level(logging.DEBUG):
        Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T', body='SECRET BODY TEXT'),
                                  PARENT_PHONE)
        use_http(monkeypatch, requests.Timeout())
        Msg91Provider('sms').send(DELIVERY, rendered('sms', provider_template_id='T'), PARENT_PHONE)
    for secret in (KEY, PARENT_PHONE, PARENT_MSISDN, 'SECRET BODY TEXT', 'Aarav', 'Sunrise'):
        assert secret not in caplog.text
    assert 'auth_failed' in caplog.text
