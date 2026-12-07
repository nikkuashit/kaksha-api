"""Hardening: CSRF, throttling, email/db settings + checks, registration removal,
logging, exception handling, dead-code removal."""
import hashlib
import hmac
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.checks import run_checks
from django.test import Client, override_settings
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

User = get_user_model()
BASE = Path(settings.BASE_DIR)


# ------------------------------------------------------------------ 1. CSRF
class TestCsrf:
    def test_middleware_enabled(self):
        assert 'django.middleware.csrf.CsrfViewMiddleware' in settings.MIDDLEWARE

    def test_no_jwt_cookie_settings(self):
        assert not {'JWT_AUTH_COOKIE', 'JWT_AUTH_REFRESH_COOKIE'} & set(settings.REST_AUTH)
        assert settings.REST_AUTH['JWT_AUTH_HTTPONLY'] is False   # refresh token travels in the body

    def test_admin_login_post_without_token_is_403(self, db):
        User.objects.create_superuser('boss', 'b@example.com', 'pw-Boss-123')
        c = Client(enforce_csrf_checks=True)
        r = c.post('/admin/login/', {'username': 'boss', 'password': 'pw-Boss-123', 'next': '/admin/'})
        assert r.status_code == 403

    def test_admin_login_post_with_token_works(self, db):
        User.objects.create_superuser('boss', 'b@example.com', 'pw-Boss-123')
        c = Client(enforce_csrf_checks=True)
        c.get('/admin/login/')
        token = c.cookies['csrftoken'].value
        r = c.post('/admin/login/', {'username': 'boss', 'password': 'pw-Boss-123', 'next': '/admin/',
                                     'csrfmiddlewaretoken': token})
        assert r.status_code == 302

    def test_api_login_and_jwt_post_work_without_csrf(self, db):
        User.objects.create_user('u1', 'u1@example.com', 'pw-User-123')
        c = APIClient(enforce_csrf_checks=True)
        r = c.post('/auth/login/', {'username': 'u1', 'password': 'pw-User-123'}, format='json')
        assert r.status_code == 200, r.content
        c.credentials(HTTP_AUTHORIZATION='Bearer ' + r.data['access'])
        r2 = c.post('/auth/logout/', {}, format='json')
        assert r2.status_code != 403

    def test_razorpay_webhook_accepts_signed_request_without_csrf(self, db, monkeypatch):
        monkeypatch.setattr(settings, 'RAZORPAY_WEBHOOK_SECRET', 'whsec')
        body = json.dumps({'event': 'unknown.event'}).encode()
        sig = hmac.new(b'whsec', body, hashlib.sha256).hexdigest()
        c = Client(enforce_csrf_checks=True)
        r = c.post('/fees/webhooks/razorpay/', body, content_type='application/json', HTTP_X_RAZORPAY_SIGNATURE=sig)
        assert r.status_code == 200, r.content
        bad = c.post('/fees/webhooks/razorpay/', body, content_type='application/json', HTTP_X_RAZORPAY_SIGNATURE='x')
        assert bad.status_code == 400

    def test_whatsapp_webhook_signature_checked_without_csrf(self, db, monkeypatch):
        monkeypatch.setattr(settings, 'WHATSAPP_APP_SECRET', 'appsec')
        body = json.dumps({'entry': []}).encode()
        sig = 'sha256=' + hmac.new(b'appsec', body, hashlib.sha256).hexdigest()
        c = Client(enforce_csrf_checks=True)
        ok = c.post('/notifications/whatsapp/webhook/', body, content_type='application/json',
                    HTTP_X_HUB_SIGNATURE_256=sig)
        assert ok.status_code == 200, ok.content
        bad = c.post('/notifications/whatsapp/webhook/', body, content_type='application/json')
        assert bad.status_code == 403


# --------------------------------------------------------------- 2. throttle
@pytest.fixture
def rates(monkeypatch):
    def _set(**kw):
        for k, v in kw.items():
            monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, k, v)
    return _set


class TestThrottling:
    def test_login_ip_throttled(self, db, rates):
        rates(auth_login='3/min')
        c = APIClient()
        codes = [c.post('/auth/login/', {'username': f'nobody{i}', 'password': 'x'}, format='json').status_code
                 for i in range(5)]
        assert codes[:3] == [400] * 3 and codes[3:] == [429, 429]

    def test_per_username_lockout_across_ips(self, db):
        User.objects.create_user('victim', 'v@example.com', 'right-Pass-1')
        for i in range(5):
            c = APIClient(REMOTE_ADDR=f'10.0.0.{i}')
            assert c.post('/auth/login/', {'username': 'victim', 'password': 'bad'}, format='json').status_code == 400
        other_ip = APIClient(REMOTE_ADDR='10.9.9.9')
        r = other_ip.post('/auth/login/', {'username': 'victim', 'password': 'right-Pass-1'}, format='json')
        assert r.status_code == 429 and 'Retry-After' in r
        # other accounts unaffected
        User.objects.create_user('bystander', 'b@example.com', 'right-Pass-1')
        assert other_ip.post('/auth/login/', {'username': 'bystander', 'password': 'right-Pass-1'},
                             format='json').status_code == 200

    def test_success_resets_failures(self, db):
        User.objects.create_user('forgetful', 'f@example.com', 'right-Pass-1')
        c = APIClient()
        for _ in range(4):
            c.post('/auth/login/', {'username': 'forgetful', 'password': 'bad'}, format='json')
        assert c.post('/auth/login/', {'username': 'forgetful', 'password': 'right-Pass-1'},
                      format='json').status_code == 200
        for _ in range(4):
            assert c.post('/auth/login/', {'username': 'forgetful', 'password': 'bad'},
                          format='json').status_code == 400

    def test_signup_and_password_reset_scopes(self, db, rates):
        rates(signup='1/hour', auth_password='1/min')
        c = APIClient()
        c.post('/tenants/signup/', {}, format='json')
        assert c.post('/tenants/signup/', {}, format='json').status_code == 429
        c.post('/auth/password/reset/', {'email': 'a@example.com'}, format='json')
        assert c.post('/auth/password/reset/', {'email': 'a@example.com'}, format='json').status_code == 429

    def test_payment_actions_scoped(self, org_a, make_client, rates):
        rates(payment='1/min')
        client = make_client(org_a, 'parent')
        client.post('/fees/payment-gateway/create_payment_order/', {}, format='json')
        assert client.post('/fees/payment-gateway/create_payment_order/', {}, format='json').status_code == 429
        assert client.post('/fees/payment-gateway/verify_payment/', {}, format='json').status_code == 429

    def test_import_commit_scoped(self, org_a, make_client, rates):
        rates(import_commit='1/min')
        client = make_client(org_a, 'school_admin')
        client.post('/academics/student-imports/commit/', {}, format='json')
        assert client.post('/academics/student-imports/commit/', {}, format='json').status_code == 429

    def test_user_rate_throttle(self, org_a, make_client, rates):
        rates(user='2/min')
        client = make_client(org_a, 'school_admin')
        codes = [client.get('/auth/user/').status_code for _ in range(3)]
        assert codes[-1] == 429

    def test_health_and_branding_unaffected(self, db, rates):
        rates(anon='1/min', user='1/min')
        c = APIClient()
        for _ in range(4):
            assert c.get('/health/').status_code == 200
            assert c.get('/tenants/branding/').status_code == 200

    def test_certificate_verify_ratelimit_really_limits(self, db):
        c = APIClient()
        codes = [c.get('/certificates/verify/not-a-code/').status_code for _ in range(22)]
        assert codes[:20].count(403) == 0 and codes[20] == 403

    def test_settings_shared_cache_outside_tests(self):
        env = {**os.environ, 'DJANGO_SETTINGS_MODULE': 'kaksha.settings', 'DEBUG': 'True',
               'CACHE_DIR': '/tmp/kaksha-test-cache-dir'}
        env.pop('PYTEST_CURRENT_TEST', None)
        code = ('import sys; sys.modules.pop("pytest", None); import kaksha.settings as s; '
                'print(s.CACHES["default"]["BACKEND"], s.CACHES["default"].get("LOCATION"))')
        # pytest is imported by -c? no: fresh interpreter, so only PYTEST_* env could flag tests
        r = subprocess.run([sys.executable, '-c', code], cwd=BASE, env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert 'filebased.FileBasedCache /tmp/kaksha-test-cache-dir' in r.stdout


# ------------------------------------------------------ 3. email / database
def _settings_out(env, expr):
    full = {**os.environ, 'DJANGO_SETTINGS_MODULE': 'kaksha.settings', **env}
    full.pop('PYTEST_CURRENT_TEST', None)
    return subprocess.run([sys.executable, '-c', f'import kaksha.settings as s; print({expr})'],
                          cwd=BASE, env=full, capture_output=True, text=True)


class TestEmailDbSettings:
    def test_email_console_when_debug(self):
        r = _settings_out({'DEBUG': 'True'}, 's.EMAIL_BACKEND')
        assert r.stdout.strip().endswith('console.EmailBackend'), r.stderr

    def test_email_smtp_from_env_when_not_debug(self):
        r = _settings_out({'DEBUG': 'False', 'SECRET_KEY': 'x' * 50, 'EMAIL_HOST': 'smtp.example.com',
                           'EMAIL_PORT': '2525', 'EMAIL_USE_TLS': 'False', 'DEFAULT_FROM_EMAIL': 'a@b.c'},
                          '(s.EMAIL_BACKEND, s.EMAIL_HOST, s.EMAIL_PORT, s.EMAIL_USE_TLS, s.DEFAULT_FROM_EMAIL)')
        assert r.stdout.strip() == "('django.core.mail.backends.smtp.EmailBackend', 'smtp.example.com', 2525, False, 'a@b.c')", r.stderr

    def test_db_default_sqlite_and_db_path(self):
        r = _settings_out({'DEBUG': 'True', 'DB_PATH': '/tmp/x.sqlite3'}, "s.DATABASES['default']['NAME']")
        assert r.stdout.strip() == '/tmp/x.sqlite3', r.stderr
        r = _settings_out({'DEBUG': 'True'}, "s.DATABASES['default']['NAME']")
        assert r.stdout.strip().endswith('db.sqlite3')

    @pytest.mark.parametrize('engine,backend', [('mysql', 'mysql'), ('postgres', 'postgresql')])
    def test_db_engine_from_env(self, engine, backend):
        r = _settings_out({'DEBUG': 'True', 'DB_ENGINE': engine, 'DB_NAME': 'k', 'DB_USER': 'u',
                           'DB_PASSWORD': 'p', 'DB_HOST': 'h', 'DB_PORT': '1'},
                          "(s.DATABASES['default']['ENGINE'], s.DATABASES['default']['NAME'], s.DATABASES['default']['HOST'])")
        assert r.stdout.strip() == f"('django.db.backends.{backend}', 'k', 'h')", r.stderr

    def test_unknown_db_engine_fails_loudly(self):
        r = _settings_out({'DEBUG': 'True', 'DB_ENGINE': 'oracle'}, '1')
        assert r.returncode != 0 and 'DB_ENGINE' in r.stderr


def _deploy_ids():
    return {m.id for m in run_checks(include_deployment_checks=True) if m.id and m.id.startswith('kaksha.')}


class TestDeployChecks:
    def test_sqlite_warning_console_error_and_empty_host(self):
        with override_settings(DEBUG=False, EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend'):
            ids = _deploy_ids()
        assert 'kaksha.W003' in ids and 'kaksha.E003' in ids

    def test_smtp_without_host_warns(self):
        with override_settings(DEBUG=False, EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend', EMAIL_HOST=''):
            ids = _deploy_ids()
        assert 'kaksha.W004' in ids and 'kaksha.E003' not in ids

    def test_configured_smtp_is_clean(self):
        with override_settings(DEBUG=False, EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
                               EMAIL_HOST='smtp.example.com'):
            ids = _deploy_ids()
        assert 'kaksha.E003' not in ids and 'kaksha.W004' not in ids

    def test_silent_in_debug(self):
        with override_settings(DEBUG=True):
            assert not ({'kaksha.W003', 'kaksha.E003', 'kaksha.W004'} & _deploy_ids())


# -------------------------------------------------------- 4. registration
def test_registration_route_removed(db):
    c = APIClient()
    r = c.post('/auth/registration/', {'username': 'x', 'email': 'x@example.com',
                                       'password1': 'Zx9-pass-word', 'password2': 'Zx9-pass-word'}, format='json')
    assert r.status_code == 404
    assert not User.objects.filter(username='x').exists()


# ------------------------------------------------------------ 5. logging
class TestLogging:
    def test_logging_configured(self):
        assert settings.LOGGING['loggers']['kaksha']['level'] == settings.LOG_LEVEL
        assert 'django.request' in settings.LOGGING['loggers']

    def test_sms_never_logs_message_or_credentials(self, caplog, capsys, settings):
        from notifications.sms_service import SMSService
        caplog.set_level(logging.DEBUG)
        for debug, enabled in ((True, False), (True, True), (False, True)):
            settings.DEBUG = debug
            svc = SMSService()
            svc.enabled = enabled
            svc.send_credentials('+919876543210', 'ravi.k', 'S3cretPassw0rd!', name='Ravi')
        text = caplog.text + capsys.readouterr().out
        for forbidden in ('S3cretPassw0rd', 'Your Kaksha account', 'ravi.k', 'Dear Ravi', '9876543210'):
            assert forbidden not in text
        assert '3210' in text

    def test_no_print_in_runtime_code(self):
        import re
        offenders = []
        for path in BASE.rglob('*.py'):
            rel = path.relative_to(BASE)
            if rel.parts[0] in ('.venv', 'tests', 'migrations') or 'management' in rel.parts or \
                    'migrations' in rel.parts or len(rel.parts) == 1 or rel.parts[0] == 'deploy':
                continue
            if re.search(r'^\s*print\(', path.read_text(), re.M):
                offenders.append(str(rel))
        # sms_service keeps one DEBUG-only masked print
        assert offenders == ['notifications/sms_service.py']


# ------------------------------------------------------------- 6. errors
class TestExceptionHandling:
    def test_no_bare_except(self):
        import re
        bad = [str(p.relative_to(BASE)) for p in BASE.rglob('*.py')
               if '.venv' not in p.parts and 'tests' not in p.parts and len(p.relative_to(BASE).parts) > 1
               and re.search(r'^\s*except:\s*$', p.read_text(), re.M)]
        assert bad == []

    def test_handler_hides_internals_when_not_debug(self, caplog, settings):
        from kaksha.exception_handler import api_exception_handler
        settings.DEBUG = False
        with caplog.at_level(logging.ERROR, logger='kaksha.api'):
            resp = api_exception_handler(RuntimeError('db password is hunter2'), {'request': None})
        assert resp.status_code == 500
        assert resp.data == {'detail': 'Something went wrong. Please try again.'}
        assert 'hunter2' not in json.dumps(resp.data)
        assert resp['X-Request-ID'] in caplog.text and 'hunter2' in caplog.text  # logged server-side only

    def test_handler_delegates_normal_errors(self):
        from rest_framework.exceptions import NotFound
        from kaksha.exception_handler import api_exception_handler
        resp = api_exception_handler(NotFound('nope'), {'request': None})
        assert resp.status_code == 404 and resp.data['detail'] == 'nope'

    def test_unhandled_view_exception_returns_generic_500(self, db, settings, monkeypatch):
        from tenants.views import BrandingView

        def boom(self, request):
            raise RuntimeError('secret internals')
        monkeypatch.setattr(BrandingView, 'get', boom)
        settings.DEBUG = False
        r = APIClient(raise_request_exception=False).get('/tenants/branding/')
        assert r.status_code == 500
        assert r.json() == {'detail': 'Something went wrong. Please try again.'}

    def test_client_message_helper(self):
        from django.core.exceptions import ValidationError
        from kaksha.errors import client_message
        assert client_message(ValidationError('Visitor already checked in.')) == 'Visitor already checked in.'
        assert 'secret' not in client_message(RuntimeError('secret path /etc/x'))


# ------------------------------------------------------------ 7. dead code
class TestDeadCode:
    def test_dead_apps_removed(self):
        for name in ('schools', 'certificates', 'src'):
            assert not (BASE / name).exists()

    def test_create_superuser_refuses_outside_debug(self, settings, capsys):
        settings.DEBUG = False
        sys.path.insert(0, str(BASE))
        try:
            import create_superuser
        finally:
            sys.path.pop(0)
        assert create_superuser.main(environ={}, prompt=lambda *_: 'x') == 1
        assert 'DEBUG is False' in capsys.readouterr().err

    def test_create_superuser_uses_given_password_not_default(self, db, settings):
        settings.DEBUG = True
        sys.path.insert(0, str(BASE))
        try:
            import create_superuser
        finally:
            sys.path.pop(0)
        assert create_superuser.main(environ={}, prompt=lambda *_: 'Chosen-Pw-1') == 0
        u = User.objects.get(username='admin')
        assert u.check_password('Chosen-Pw-1') and not u.check_password('admin123')

    def test_swagger_metadata_updated(self):
        src = (BASE / 'kaksha' / 'urls.py').read_text()
        assert 'schoolapi.com' not in src and 'yourapp.com' not in src and 'dj_rest_auth.registration' not in src
