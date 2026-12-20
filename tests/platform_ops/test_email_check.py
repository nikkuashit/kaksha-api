"""Testing email: the stage-by-stage checker, the management command, the console button and the lead alerts."""
import smtplib
import socket
from io import StringIO
from unittest import mock

import pytest
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from rest_framework.test import APIClient

from platform_ops import email_check
from platform_ops.models import Lead, LeadActivity
from tests.platform_ops.test_platform_console import bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
SMTP = 'django.core.mail.backends.smtp.EmailBackend'


@pytest.fixture
def smtp_settings(settings):
    settings.EMAIL_BACKEND = SMTP
    settings.EMAIL_HOST, settings.EMAIL_PORT = 'mail.kaksha.test', 587
    settings.EMAIL_HOST_USER, settings.EMAIL_HOST_PASSWORD = 'noreply@kaksha.test', 'SuperSecret!'
    settings.EMAIL_USE_TLS, settings.EMAIL_USE_SSL = True, False
    settings.DEFAULT_FROM_EMAIL = 'noreply@kaksha.test'
    return settings


class FakeSMTP:
    """Stands in for smtplib.SMTP so no network is touched. `fail` names the step that should break."""
    fail = None

    def __init__(self, *a, **k):
        if self.fail == 'tls_connect':
            raise ssl_error()

    def ehlo(self): pass

    def starttls(self, **k):
        if self.fail == 'starttls':
            raise ssl_error()

    def login(self, user, password):
        if self.fail == 'login':
            raise smtplib.SMTPAuthenticationError(535, b'bad credentials')

    def quit(self): pass


def ssl_error():
    import ssl
    return ssl.SSLError('wrong version number')


@pytest.fixture
def network_ok(monkeypatch):
    FakeSMTP.fail = None
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *a, **k: [('x',)])
    monkeypatch.setattr(socket, 'create_connection', lambda *a, **k: mock.Mock(close=lambda: None))
    monkeypatch.setattr(smtplib, 'SMTP', FakeSMTP)
    monkeypatch.setattr(smtplib, 'SMTP_SSL', FakeSMTP)
    return FakeSMTP


# ------------------------------------------------------------------ the checker


def test_the_summary_never_contains_the_password(smtp_settings):
    cfg = email_check.config_summary()
    assert 'SuperSecret!' not in str(cfg) and cfg['password_set'] is True and cfg['user'] == 'no***@kaksha.test'


def test_a_console_backend_is_reported_as_not_real(settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
    r = email_check.run_checks('a@b.in')
    assert not r['ok'] and r['stages'][0]['stage'] == 'config' and 'not SMTP' in r['stages'][0]['detail']


def test_missing_settings_are_named(smtp_settings):
    smtp_settings.EMAIL_HOST_PASSWORD = ''
    r = email_check.run_checks('a@b.in')
    assert not r['ok'] and 'EMAIL_HOST_PASSWORD' in r['stages'][-1]['detail']


def test_every_stage_passes_and_a_message_is_sent(smtp_settings, network_ok, monkeypatch):
    monkeypatch.setattr(email_check, 'get_connection', lambda **k: mail.get_connection('django.core.mail.backends.locmem.EmailBackend'))
    r = email_check.run_checks('me@gmail.com')
    assert r['ok'] and [s['stage'] for s in r['stages']] == ['config', 'dns', 'connect', 'tls', 'login', 'send']
    assert mail.outbox and mail.outbox[0].to == ['me@gmail.com'] and 'SuperSecret!' not in str(r)


def test_check_only_sends_nothing(smtp_settings, network_ok):
    r = email_check.run_checks(None)
    assert r['ok'] and r['stages'][-1]['stage'] == 'login' and not mail.outbox


def test_each_failure_says_which_step_and_what_to_do(smtp_settings, network_ok, monkeypatch):
    network_ok.fail = 'login'
    r = email_check.run_checks('a@b.in')
    assert [s['stage'] for s in r['stages']][-1] == 'login' and not r['ok'] and 'username or password' in r['stages'][-1]['detail']
    network_ok.fail = 'starttls'
    assert 'port matches' in email_check.run_checks('a@b.in')['stages'][-1]['detail']
    network_ok.fail = None
    monkeypatch.setattr(socket, 'create_connection', mock.Mock(side_effect=socket.timeout()))
    r = email_check.run_checks('a@b.in')
    assert r['stages'][-1]['stage'] == 'connect' and 'blocked' in r['stages'][-1]['detail']
    monkeypatch.setattr(socket, 'getaddrinfo', mock.Mock(side_effect=socket.gaierror('nodename nor servname')))
    assert email_check.run_checks('a@b.in')['stages'][-1]['stage'] == 'dns'


def test_a_refused_from_address_is_explained(smtp_settings, network_ok, monkeypatch):
    class Boom:
        def __init__(self, *a, **k): pass
        def send_messages(self, msgs): raise smtplib.SMTPSenderRefused(553, b'not allowed', 'x@y.z')
        def open(self): pass
        def close(self): pass
    monkeypatch.setattr(email_check, 'get_connection', lambda **k: Boom())
    r = email_check.run_checks('a@b.in')
    assert r['stages'][-1]['stage'] == 'send' and 'From address' in r['stages'][-1]['detail']


# ------------------------------------------------------------------ the command


def test_command_needs_an_address_or_check_only(smtp_settings):
    with pytest.raises(CommandError):
        call_command('send_test_email', stdout=StringIO())


def test_command_prints_the_stages_and_fails_loudly(smtp_settings, network_ok):
    out = StringIO()
    call_command('send_test_email', check_only=True, stdout=out)
    text = out.getvalue()
    assert 'login' in text and 'Email works' in text and 'SuperSecret!' not in text
    network_ok.fail = 'login'
    with pytest.raises(CommandError, match='NOT working'):
        call_command('send_test_email', check_only=True, stdout=StringIO())


# ------------------------------------------------------------------ the console button


URL = '/platform/settings/test-email/'


def test_the_owner_runs_the_test_and_it_is_audited(owner, smtp_settings, network_ok, monkeypatch):
    monkeypatch.setattr(email_check, 'get_connection', lambda **k: mail.get_connection('django.core.mail.backends.locmem.EmailBackend'))
    r = bearer(owner).post(URL, {'to': 'boss@gmail.com'}, format='json')
    assert r.status_code == 200 and r.json()['ok'] and r.json()['to'] == 'boss@gmail.com'
    assert 'SuperSecret!' not in r.content.decode()
    from tenants.models import AuditLog
    assert AuditLog.objects.filter(object_repr='email test').exists()


def test_it_defaults_to_the_owners_own_address_and_refuses_junk(owner, smtp_settings, network_ok, monkeypatch):
    monkeypatch.setattr(email_check, 'get_connection', lambda **k: mail.get_connection('django.core.mail.backends.locmem.EmailBackend'))
    assert bearer(owner).post(URL, {}, format='json').json()['to'] == 'boss@kaksha.test'
    assert bearer(owner).post(URL, {'to': 'not-an-email'}, format='json').status_code == 400


def test_only_the_owner_may_test_email(owner, smtp_settings):
    for role in ('support', 'sales', 'accounts', 'analyst'):
        assert bearer(make_member(role, f'{role}-em')).post(URL, {}, format='json').status_code == 403
    assert APIClient().post(URL, {}, format='json').status_code in (401, 403)


def test_a_failed_test_is_a_200_with_the_failing_stage(owner, smtp_settings, network_ok):
    network_ok.fail = 'login'
    r = bearer(owner).post(URL, {'to': 'boss@gmail.com'}, format='json').json()
    assert r['ok'] is False and r['stages'][-1]['stage'] == 'login'


# ------------------------------------------------------------------ the lead alert is never silent


FORM, LEADS = '/platform/public/leads/', '/platform/leads/'


def post_lead(**kw):
    data = {'school_name': 'Sunrise School', 'contact_name': 'Asha', 'phone': '9876543210', 'city': 'Raipur'}
    data.update(kw)
    return APIClient().post(FORM, data, format='json', REMOTE_ADDR='4.4.4.4')


def activity():
    return list(LeadActivity.objects.filter(kind='email').values_list('body', flat=True))


def test_the_lead_records_that_the_alert_was_sent(settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.LEAD_NOTIFY_EMAIL = 'sales@kaksha.test'
    assert post_lead().status_code == 200
    assert len(mail.outbox) == 1 and activity()[0].startswith('Alert email sent to sales@kaksha.test')


def test_a_missing_notify_address_is_recorded_not_hidden(settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.LEAD_NOTIFY_EMAIL = ''
    assert post_lead().status_code == 200 and Lead.objects.count() == 1
    assert activity()[0].startswith('No alert email') and 'LEAD_NOTIFY_EMAIL' in activity()[0]


def test_a_failing_mail_server_still_saves_the_lead_and_says_so(settings, monkeypatch):
    settings.LEAD_NOTIFY_EMAIL = 'sales@kaksha.test'
    monkeypatch.setattr('platform_ops.views_sales.send_mail', mock.Mock(side_effect=smtplib.SMTPAuthenticationError(535, b'no')))
    r = post_lead()
    assert r.status_code == 200 and Lead.objects.count() == 1
    assert activity()[0].startswith('Alert email FAILED') and 'send_test_email' in activity()[0]


def test_the_list_shows_what_happened_to_each_alert(owner, settings, monkeypatch):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.LEAD_NOTIFY_EMAIL = 'sales@kaksha.test'
    post_lead(school_name='Sent One', phone='9876543210')
    settings.LEAD_NOTIFY_EMAIL = ''
    post_lead(school_name='Off One', phone='9123456780')
    settings.LEAD_NOTIFY_EMAIL = 'sales@kaksha.test'
    monkeypatch.setattr('platform_ops.views_sales.send_mail', mock.Mock(side_effect=OSError('down')))
    post_lead(school_name='Failed One', phone='9012345678')
    rows = {r['school_name']: r['alert'] for r in bearer(owner).get(LEADS).json()['results']}
    assert rows == {'Sent One': 'sent', 'Off One': 'off', 'Failed One': 'failed'}


def test_a_browser_form_post_that_is_rate_limited_goes_back_to_the_page_not_to_json(settings, monkeypatch):
    from rest_framework.throttling import SimpleRateThrottle
    settings.FRONTEND_URL = 'https://kaksha.test'
    monkeypatch.setattr(SimpleRateThrottle, 'THROTTLE_RATES', {**SimpleRateThrottle.THROTTLE_RATES, 'lead_form': '2/hour'})
    last = None
    for i in range(4):
        last = APIClient().post(FORM, {'school_name': f'S{i}', 'phone': f'98765432{i:02d}'}, REMOTE_ADDR='3.3.3.3')
    assert last.status_code == 303 and last['Location'] == 'https://kaksha.test/#call-error'
