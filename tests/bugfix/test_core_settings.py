"""Core bug fixes: settings hardening, CORS, JWT/blacklist, default permissions, docs access."""
import datetime
import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

BASE = Path(settings.BASE_DIR)
User = get_user_model()


def _import_settings(env):
    full = {**os.environ, 'DJANGO_SETTINGS_MODULE': 'kaksha.settings', **env}
    return subprocess.run(
        [sys.executable, '-c', 'import kaksha.settings as s; print("OK", s.DEBUG)'],
        cwd=BASE, env=full, capture_output=True, text=True,
    )


def test_missing_secret_key_refuses_to_start_when_not_debug():  # API-CFG-U01
    r = _import_settings({'DEBUG': 'False', 'SECRET_KEY': ''})
    assert r.returncode != 0
    assert 'SECRET_KEY' in r.stderr


def test_secret_key_with_debug_false_starts():
    r = _import_settings({'DEBUG': 'False', 'SECRET_KEY': 'x' * 50})
    assert r.returncode == 0, r.stderr


def test_debug_default_is_false_and_no_hardcoded_key():
    src = (BASE / 'kaksha' / 'settings.py').read_text()
    assert 'config("DEBUG", default=False' in src
    assert 'django-insecure' not in src


def test_cors_allow_all_is_off_and_htaccess_has_no_wildcard():  # API-CFG-F01
    assert settings.CORS_ALLOW_ALL_ORIGINS is False
    # The repo no longer ships an API .htaccess (cPanel's Python App manages
    # it); if anyone adds one back, it must not set a wildcard CORS header.
    for htaccess in (BASE / '.htaccess', BASE / 'deploy' / '.htaccess'):
        if htaccess.exists():
            assert 'Access-Control-Allow-Origin "*"' not in htaccess.read_text()


def test_cors_evil_origin_not_reflected(anon_client):  # API-CFG-F01 / F02
    r = anon_client.get('/tenants/branding/', HTTP_ORIGIN='https://evil.test')
    assert 'Access-Control-Allow-Origin' not in r


def test_cors_tenant_subdomain_allowed_and_lookalike_not(anon_client):
    base = settings.TENANT_BASE_DOMAIN
    ok = anon_client.get('/tenants/branding/', HTTP_ORIGIN=f'https://svp.{base}')
    assert ok['Access-Control-Allow-Origin'] == f'https://svp.{base}'
    assert ok['Access-Control-Allow-Credentials'] == 'true'
    for bad in (f'http://svp.{base}', f'https://svp.{base}.evil.test', f'https://evilkaksha.curiositydesk.com'):
        r = anon_client.get('/tenants/branding/', HTTP_ORIGIN=bad)
        assert 'Access-Control-Allow-Origin' not in r, bad


def test_cors_preflight_from_evil_origin_has_no_allow_origin(anon_client):
    r = anon_client.options(
        '/accounts/users/', HTTP_ORIGIN='https://evil.test',
        HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST',
    )
    assert 'Access-Control-Allow-Origin' not in r


def test_token_blacklist_installed():  # API-CFG-U04
    assert 'rest_framework_simplejwt.token_blacklist' in settings.INSTALLED_APPS


def test_rotated_refresh_token_cannot_be_reused(anon_client, make_client, org_a):  # API-AUTH-F08
    c = make_client(org_a, 'school_admin')
    login = anon_client.post('/auth/login/', {'username': c.user.username, 'password': 'Test@12345'}, format='json')
    assert login.status_code == 200, login.content
    old = login.data['refresh']
    first = anon_client.post('/auth/token/refresh/', {'refresh': old}, format='json')
    assert first.status_code == 200
    again = anon_client.post('/auth/token/refresh/', {'refresh': old}, format='json')
    assert again.status_code == 401


def test_logout_revokes_refresh_token(anon_client, make_client, org_a):
    c = make_client(org_a, 'school_admin')
    login = anon_client.post('/auth/login/', {'username': c.user.username, 'password': 'Test@12345'}, format='json')
    refresh = login.data['refresh']
    out = anon_client.post('/auth/logout/', {'refresh': refresh}, format='json')
    assert out.status_code == 200
    assert anon_client.post('/auth/token/refresh/', {'refresh': refresh}, format='json').status_code == 401


def test_default_permission_is_authenticated_and_plain_jwt():
    drf = settings.REST_FRAMEWORK
    assert drf['DEFAULT_PERMISSION_CLASSES'] == ('rest_framework.permissions.IsAuthenticated',)
    # Token (JWT) sign-in only, never cookie sessions. The class is SimpleJWT plus the in-memory look-in profile.
    assert drf['DEFAULT_AUTHENTICATION_CLASSES'] == ('accounts.authentication.KakshaJWTAuthentication',)
    from rest_framework_simplejwt.authentication import JWTAuthentication
    from accounts.authentication import KakshaJWTAuthentication
    assert issubclass(KakshaJWTAuthentication, JWTAuthentication)


def test_anonymous_blocked_on_default_permission_views(anon_client):
    assert anon_client.get('/accounts/roles/').status_code == 401


def test_public_endpoints_still_public(anon_client):
    assert anon_client.get('/tenants/branding/').status_code == 200
    assert anon_client.get('/tenants/plans/').status_code == 200
    assert anon_client.post('/tenants/demo-login/').status_code == 200
    # signup is reachable (400 for an empty body, not 401)
    assert anon_client.post('/tenants/signup/', {}, format='json').status_code == 400
    # login is reachable (400 for bad credentials, not 401/403)
    assert anon_client.post('/auth/login/', {'username': 'x', 'password': 'y'}, format='json').status_code == 400


def test_public_endpoints_ignore_a_stale_token(org_a):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION='Bearer not-a-token', HTTP_X_ORG_SLUG=org_a.slug)
    assert client.get('/tenants/branding/').status_code == 200
    assert client.post('/tenants/demo-login/').status_code == 200


@pytest.mark.parametrize('method', ['get', 'post'])
def test_expired_token_gives_401(make_client, org_a, method):
    c = make_client(org_a, 'school_admin')
    token = AccessToken.for_user(c.user)
    token.set_exp(from_time=datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc),
                  lifetime=datetime.timedelta(minutes=5))
    c.credentials(HTTP_AUTHORIZATION=f'Bearer {token}', HTTP_X_ORG_SLUG=org_a.slug)
    r = getattr(c, method)('/accounts/users/')
    assert r.status_code == 401


def test_docs_not_public_when_not_debug(anon_client, make_client, org_a):
    assert not settings.DEBUG  # pytest-django forces DEBUG False
    assert anon_client.get('/swagger/').status_code in (401, 403)
    assert anon_client.get('/redoc/').status_code in (401, 403)
    assert make_client(org_a, 'school_admin').get('/swagger/?format=openapi').status_code in (401, 403)
    sa = make_client(org_a, 'super_admin')
    assert sa.get('/redoc/').status_code == 200  # (UI page; schema generation is exercised elsewhere)


def test_deploy_check_flags_empty_webhook_secrets(settings):  # API-CFG-U02 / U03
    from kaksha.checks import required_secrets_check
    settings.DEBUG = False
    settings.RAZORPAY_WEBHOOK_SECRET = ''
    settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN = ''
    ids = {e.id for e in required_secrets_check(None)}
    assert ids == {'kaksha.E001', 'kaksha.E002'}
    settings.RAZORPAY_WEBHOOK_SECRET = 'a'
    settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN = 'b'
    assert required_secrets_check(None) == []


def test_requirements_lists_runtime_deps():  # API-CFG-U08
    text = (BASE / 'requirements.txt').read_text().lower()
    for pkg in ('openpyxl', 'firebase-admin', 'django-ratelimit'):
        assert pkg in text
