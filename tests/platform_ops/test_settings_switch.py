"""The owner's switch for sign-up verification, and the checks that must pass before it can be turned on."""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from platform_ops.models import PlatformSetting
from tenants import signup_verification as sv
from tenants.models import AuditLog
from tests.platform_ops.test_platform_console import ROLES, bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
URL = '/platform/settings/'


@pytest.fixture
def ready(settings):
    """Email and SMS both properly set up (the state the owner wants before switching on)."""
    settings.EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
    settings.EMAIL_HOST, settings.EMAIL_HOST_USER, settings.EMAIL_HOST_PASSWORD = 'mail.k.test', 'info@k.test', 'pw'
    settings.NOTIFY_PROVIDER, settings.NOTIFY_PROVIDER_TEST_MODE = 'twilio', False
    settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN, settings.TWILIO_SMS_FROM = 'AC1', 'tok', '+12025550100'


def test_only_the_owner_sees_or_changes_the_switches(owner, org_a, make_client):
    assert bearer(owner).get(URL).status_code == 200
    for role in ROLES:
        c = bearer(make_member(role, f'{role}-s'))
        assert c.get(URL).status_code == 403 and c.patch(URL, {'signup_verification': False}, format='json').status_code == 403
    assert make_client(org_a, 'school_admin').get(URL).status_code == 403


def test_it_starts_off_and_says_why_it_cannot_be_turned_on_yet(owner, settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    body = bearer(owner).get(URL).json()['signup_verification']
    assert body['enabled'] is False and body['source'] == 'environment' and body['can_enable'] is False
    assert {c['key']: c['ok'] for c in body['checks']} == {'email': False, 'sms': False}
    assert 'EMAIL_HOST' in body['checks'][0]['detail'] or 'not SMTP' in body['checks'][0]['detail']
    assert 'provider' in body['checks'][1]['detail'].lower()
    r = bearer(owner).patch(URL, {'signup_verification': True, 'confirm_sms_text': True}, format='json')
    assert r.status_code == 400 and len(r.json()['failed']) == 2
    assert not PlatformSetting.objects.exists()


def test_test_mode_blocks_it_even_with_everything_else_set(owner, ready, settings):
    settings.NOTIFY_PROVIDER_TEST_MODE = True
    checks = {c['key']: c for c in bearer(owner).get(URL).json()['signup_verification']['checks']}
    assert checks['email']['ok'] and not checks['sms']['ok'] and 'Test mode' in checks['sms']['detail']


def test_it_needs_the_dlt_confirmation_then_turns_on_and_the_form_is_told(owner, ready):
    c = bearer(owner)
    assert c.get(URL).json()['signup_verification']['can_enable'] is True
    missing = c.patch(URL, {'signup_verification': True}, format='json')
    assert missing.status_code == 400 and missing.json()['failed'][0]['key'] == 'dlt'
    on = c.patch(URL, {'signup_verification': True, 'confirm_sms_text': True}, format='json')
    assert on.status_code == 200
    body = on.json()['signup_verification']
    assert body['enabled'] is True and body['source'] == 'switch' and body['sms_text_confirmed'] and body['updated_by'] == 'boss'
    assert sv.verification_required() is True
    assert APIClient().get('/tenants/signup/config/').json()['verification_required'] is True
    assert AuditLog.objects.filter(model_name='platform_ops.PlatformSetting').count() == 1


def test_the_confirmation_is_remembered_so_it_is_asked_once(owner, ready):
    c = bearer(owner)
    c.patch(URL, {'signup_verification': True, 'confirm_sms_text': True}, format='json')
    c.patch(URL, {'signup_verification': False}, format='json')
    assert c.patch(URL, {'signup_verification': True}, format='json').status_code == 200


def test_turning_it_off_always_works_even_when_nothing_is_ready(owner, ready, settings):
    c = bearer(owner)
    c.patch(URL, {'signup_verification': True, 'confirm_sms_text': True}, format='json')
    settings.NOTIFY_PROVIDER_TEST_MODE = True                       # something broke afterwards
    off = c.patch(URL, {'signup_verification': False}, format='json')
    assert off.status_code == 200 and off.json()['signup_verification']['enabled'] is False
    assert APIClient().get('/tenants/signup/config/').json()['verification_required'] is False


def test_the_switch_beats_the_environment_both_ways(owner, settings):
    settings.SIGNUP_REQUIRE_VERIFICATION = True
    assert sv.verification_required() is True
    PlatformSetting.objects.create(key='signup_verification', value={'enabled': False})
    assert sv.verification_required() is False
    settings.SIGNUP_REQUIRE_VERIFICATION = False
    PlatformSetting.objects.filter(key='signup_verification').update(value={'enabled': True})
    assert sv.verification_required() is True
    PlatformSetting.objects.all().delete()
    assert sv.verification_required() is False                      # no row: the environment decides again


def test_a_signup_is_refused_without_codes_once_the_switch_is_on(owner, ready):
    bearer(owner).patch(URL, {'signup_verification': True, 'confirm_sms_text': True}, format='json')
    payload = {'first_name': 'A', 'last_name': 'B', 'email': 'a@b.in', 'username': 'ab', 'password': 'SecurePass123!',
               'organization_name': 'S', 'slug': 'sss', 'school_name': 'S', 'address_line1': 'x', 'city': 'c',
               'state': 's', 'postal_code': '1'}
    r = APIClient().post('/tenants/signup/', payload, format='json')
    assert r.status_code == 400 and 'phone' in r.json()                  # no phone, no codes: refused


def test_nothing_to_change_is_an_error(owner):
    assert bearer(owner).patch(URL, {}, format='json').status_code == 400
