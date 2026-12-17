"""Sign-up verification: one-time codes for email and mobile, and every abuse limit that protects the SMS bill."""
import re
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import UserProfile
from tenants import signup_verification as sv
from tenants.models import Organization, SignupVerification

pytestmark = pytest.mark.django_db
CODE_URL = '/tenants/signup/code/'
CONFIRM_URL = '/tenants/signup/code/confirm/'
SIGNUP_URL = '/tenants/signup/'
EMAIL, PHONE, MSISDN = 'priya@newschool.edu', '98765 43210', '919876543210'


@pytest.fixture(autouse=True)
def on(settings):
    settings.SIGNUP_REQUIRE_VERIFICATION = True
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'


@pytest.fixture
def sms(monkeypatch):
    """Capture the SMS codes instead of sending them."""
    sent = []
    monkeypatch.setattr(sv, 'send_phone_code', lambda msisdn, code: sent.append((msisdn, code)) or True)
    return sent


def post(url, data, ip='10.0.0.1'):
    return APIClient().post(url, data, format='json', REMOTE_ADDR=ip)


def ask(channel, target, ip='10.0.0.1'):
    return post(CODE_URL, {'channel': channel, 'target': target}, ip)


def email_code():
    return re.search(r'code is (\d{6})', mail.outbox[-1].body).group(1)


def age_all(seconds):
    """Pretend the earlier sends happened `seconds` ago (clears the resend wait without waiting)."""
    SignupVerification.objects.update(created_at=timezone.now() - timedelta(seconds=seconds))


def verify_both(sms_codes, ip='10.0.0.1'):
    assert ask('email', EMAIL, ip).status_code == 200
    assert ask('phone', PHONE, ip).status_code == 200
    e = post(CONFIRM_URL, {'channel': 'email', 'target': EMAIL, 'code': email_code()}, ip).json()['token']
    p = post(CONFIRM_URL, {'channel': 'phone', 'target': PHONE, 'code': sms_codes[-1][1]}, ip).json()['token']
    return e, p


def signup_payload(e, p, **kw):
    data = {'first_name': 'Priya', 'last_name': 'Verma', 'email': EMAIL, 'phone': PHONE, 'username': 'priya.new',
            'password': 'SecurePass123!', 'organization_name': 'New Horizon School', 'slug': 'new-horizon',
            'school_name': 'New Horizon School', 'address_line1': '55 Park Ave', 'city': 'Mumbai',
            'state': 'Maharashtra', 'postal_code': '400001', 'email_verification': e, 'phone_verification': p}
    data.update(kw)
    return data


# ------------------------------------------------------------------ the happy path


def test_full_flow_verifies_both_and_creates_the_school_with_the_phone(sms):
    e, p = verify_both(sms)
    assert sms[-1][0] == MSISDN and len(sms[-1][1]) == 6
    r = post(SIGNUP_URL, signup_payload(e, p))
    assert r.status_code == 201, r.content
    org = Organization.objects.get(slug='new-horizon')
    assert UserProfile.objects.get(user__username='priya.new').phone == '+919876543210'
    assert org.school.phone == '+919876543210'


def test_codes_are_stored_only_as_a_hash(sms):
    ask('phone', PHONE)
    row = SignupVerification.objects.get()
    assert sms[-1][1] not in (row.code_hash, row.target) and len(row.code_hash) == 64


def test_email_code_is_delivered_by_email_and_phone_code_by_sms(sms):
    assert ask('email', EMAIL).status_code == 200 and len(mail.outbox) == 1 and mail.outbox[0].to == [EMAIL]
    assert ask('phone', PHONE).status_code == 200 and len(sms) == 1


# ------------------------------------------------------------------ sign-up needs the proof


def test_signup_without_verification_is_refused(sms):
    r = post(SIGNUP_URL, signup_payload('', ''))
    assert r.status_code == 400 and 'email_verification' in r.json() and 'phone_verification' in r.json()
    assert not Organization.objects.filter(slug='new-horizon').exists()


def test_signup_needs_a_valid_indian_phone(sms):
    e, p = verify_both(sms)
    r = post(SIGNUP_URL, signup_payload(e, p, phone='12345'))
    assert r.status_code == 400 and 'phone' in r.json()


def test_a_token_only_works_for_the_address_it_was_issued_for(sms):
    e, p = verify_both(sms)
    r = post(SIGNUP_URL, signup_payload(e, p, email='someone.else@newschool.edu'))
    assert r.status_code == 400 and 'email_verification' in r.json()
    r = post(SIGNUP_URL, signup_payload(e, p, phone='9123456789'))
    assert r.status_code == 400 and 'phone_verification' in r.json()
    assert post(SIGNUP_URL, signup_payload(p, e)).status_code == 400            # tokens swapped
    assert not Organization.objects.filter(slug='new-horizon').exists()


def test_a_token_cannot_start_two_schools(sms):
    e, p = verify_both(sms)
    assert post(SIGNUP_URL, signup_payload(e, p)).status_code == 201
    second = post(SIGNUP_URL, signup_payload(e, p, username='other', slug='second', email='x@newschool.edu'))
    assert second.status_code == 400
    assert Organization.objects.filter(slug='second').count() == 0


def test_a_failed_signup_does_not_burn_the_verification(sms):
    e, p = verify_both(sms)
    bad = post(SIGNUP_URL, signup_payload(e, p, password='123'))
    assert bad.status_code == 400
    assert post(SIGNUP_URL, signup_payload(e, p)).status_code == 201


def test_token_expires(sms, settings):
    e, p = verify_both(sms)
    settings.SIGNUP_VERIFIED_TOKEN_SECONDS = -1
    assert post(SIGNUP_URL, signup_payload(e, p)).status_code == 400


def test_a_forged_token_is_refused(sms):
    verify_both(sms)
    assert post(SIGNUP_URL, signup_payload('forged.token', 'forged.token')).status_code == 400


def test_verification_can_be_switched_off(sms, settings):
    settings.SIGNUP_REQUIRE_VERIFICATION = False
    r = post(SIGNUP_URL, signup_payload('', '', phone=''))
    assert r.status_code == 201


# ------------------------------------------------------------------ wrong, expired and used codes


def test_wrong_codes_kill_the_code_after_the_attempt_limit(sms, settings):
    ask('phone', PHONE)
    real = sms[-1][1]
    wrong = '000000' if real != '000000' else '111111'
    for _ in range(settings.SIGNUP_CODE_MAX_ATTEMPTS):
        assert post(CONFIRM_URL, {'channel': 'phone', 'target': PHONE, 'code': wrong}).status_code == 400
    # even the RIGHT code no longer works: the code is dead and a new one must be requested
    r = post(CONFIRM_URL, {'channel': 'phone', 'target': PHONE, 'code': real})
    assert r.status_code == 400 and r.json()['detail'] == sv.GENERIC_BAD_CODE


def test_wrong_expired_and_unknown_codes_all_get_the_same_answer(sms):
    ask('phone', PHONE)
    real = sms[-1][1]
    wrong = post(CONFIRM_URL, {'channel': 'phone', 'target': PHONE, 'code': '999999' if real != '999999' else '888888'})
    unknown = post(CONFIRM_URL, {'channel': 'phone', 'target': '9123456780', 'code': real})
    SignupVerification.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    expired = post(CONFIRM_URL, {'channel': 'phone', 'target': PHONE, 'code': real})
    assert wrong.json() == unknown.json() == expired.json() == {'detail': sv.GENERIC_BAD_CODE}
    assert {wrong.status_code, unknown.status_code, expired.status_code} == {400}


def test_a_new_code_replaces_the_old_one(sms):
    ask('phone', PHONE)
    first = sms[-1][1]
    age_all(120)
    ask('phone', PHONE)
    second = sms[-1][1]
    if first != second:
        assert post(CONFIRM_URL, {'channel': 'phone', 'target': PHONE, 'code': first}).status_code == 400
    assert post(CONFIRM_URL, {'channel': 'phone', 'target': PHONE, 'code': second}).status_code == 200


def test_a_code_works_once(sms):
    ask('phone', PHONE)
    code = sms[-1][1]
    assert post(CONFIRM_URL, {'channel': 'phone', 'target': PHONE, 'code': code}).status_code == 200
    assert post(CONFIRM_URL, {'channel': 'phone', 'target': PHONE, 'code': code}).status_code == 400


def test_spaces_and_dashes_in_the_code_are_accepted(sms):
    ask('phone', PHONE)
    c = sms[-1][1]
    assert post(CONFIRM_URL, {'channel': 'phone', 'target': PHONE, 'code': f'{c[:3]} - {c[3:]}'}).status_code == 200


# ------------------------------------------------------------------ the abuse limits


def test_resend_cooldown(sms):
    assert ask('phone', PHONE).status_code == 200
    r = ask('phone', PHONE)
    assert r.status_code == 429 and int(r['Retry-After']) > 0 and 'wait' in r.json()['detail']
    assert len(sms) == 1                                                     # nothing was sent the second time


def test_per_number_hourly_and_daily_limits(sms, settings):
    for _ in range(settings.SIGNUP_CODE_TARGET_PER_HOUR):
        assert ask('phone', PHONE).status_code == 200
        age_all(61)
    blocked = ask('phone', PHONE)
    assert blocked.status_code == 429 and 'hour' in blocked.json()['detail']
    age_all(3601)                                                             # an hour later: allowed again...
    for _ in range(settings.SIGNUP_CODE_TARGET_PER_DAY - settings.SIGNUP_CODE_TARGET_PER_HOUR):
        assert ask('phone', PHONE).status_code == 200
        age_all(3601)
    day = ask('phone', PHONE)                                                 # ...until the daily limit
    assert day.status_code == 429 and 'tomorrow' in day.json()['detail']
    assert len(sms) == settings.SIGNUP_CODE_TARGET_PER_DAY


def test_one_caller_cannot_walk_through_many_numbers(sms, settings):
    for i in range(settings.SIGNUP_CODE_IP_TARGETS_PER_HOUR):
        assert ask('phone', f'98765432{i:02d}', ip='9.9.9.9').status_code == 200
    r = ask('phone', '9876543299', ip='9.9.9.9')
    assert r.status_code == 429 and 'different' in r.json()['detail']
    assert len(sms) == settings.SIGNUP_CODE_IP_TARGETS_PER_HOUR
    assert ask('phone', '9876543299', ip='8.8.8.8').status_code == 200        # another caller is unaffected


def test_one_caller_hourly_send_limit(sms, settings):
    settings.SIGNUP_CODE_IP_TARGETS_PER_HOUR = 99
    settings.SIGNUP_CODE_TARGET_PER_HOUR = 99
    settings.SIGNUP_CODE_TARGET_PER_DAY = 99
    for _ in range(settings.SIGNUP_CODE_IP_PER_HOUR):
        assert ask('phone', PHONE, ip='7.7.7.7').status_code == 200
        age_all(61)
    assert ask('phone', PHONE, ip='7.7.7.7').status_code == 429


def test_global_daily_sms_cap_pauses_new_codes_but_not_email(sms, settings):
    settings.SIGNUP_SMS_DAILY_CAP = 2
    assert ask('phone', '9876543201', ip='1.1.1.1').status_code == 200
    assert ask('phone', '9876543202', ip='2.2.2.2').status_code == 200
    r = ask('phone', '9876543203', ip='3.3.3.3')
    assert r.status_code == 503 and r['Retry-After'] and len(sms) == 2
    assert ask('email', EMAIL, ip='3.3.3.3').status_code == 200


def test_only_indian_mobile_numbers_get_an_sms(sms):
    for bad in ('+14155550100', '12345', '', '0044 7911 123456', '9876543', '5876543210', 'abcdefghij'):
        r = ask('phone', bad)
        assert r.status_code == 400, bad
    assert sms == []
    assert ask('phone', '+91 98765-43210').status_code == 200 and sms[-1][0] == MSISDN


def test_bad_and_throwaway_emails_are_refused_without_sending(sms):
    for bad in ('', 'not-an-email', 'a@b', 'x@mailinator.com', 'x@YOPMAIL.com'):
        assert ask('email', bad).status_code == 400, bad
    assert mail.outbox == []


def test_an_email_that_already_has_an_account_is_told_to_sign_in(sms):
    get_user_model().objects.create_user('taken', EMAIL, 'Passw0rd!x')
    r = ask('email', EMAIL.upper())
    assert r.status_code == 400 and 'already exists' in r.json()['detail'] and mail.outbox == []


def test_unknown_channel_is_refused(sms):
    assert post(CODE_URL, {'channel': 'fax', 'target': EMAIL}).status_code == 400
    assert post(CONFIRM_URL, {'channel': 'fax', 'target': EMAIL, 'code': '123456'}).status_code == 400
    assert post(CODE_URL, {}).status_code == 400


def test_a_send_that_fails_costs_the_person_nothing(monkeypatch):
    monkeypatch.setattr(sv, 'send_phone_code', lambda *a: False)
    r = ask('phone', PHONE)
    assert r.status_code == 503 and SignupVerification.objects.count() == 0
    monkeypatch.setattr(sv, 'send_phone_code', lambda *a: (_ for _ in ()).throw(RuntimeError('provider down')))
    assert ask('phone', PHONE).status_code == 503 and SignupVerification.objects.count() == 0


def test_the_public_endpoints_never_return_the_code(sms):
    r = ask('phone', PHONE)
    assert sms[-1][1] not in r.content.decode()
    assert set(r.json()) == {'target', 'expires_in', 'resend_after'}


def test_test_mode_blocks_sms_to_other_numbers_through_the_real_provider(settings):
    """Through the real hub provider path (no patching): test mode only lets whitelisted numbers through."""
    settings.NOTIFY_PROVIDER = 'twilio'
    settings.NOTIFY_PROVIDER_TEST_MODE = True
    settings.NOTIFY_TEST_NUMBERS = ['9424144355']
    assert ask('phone', '9876543210').status_code == 503
    assert SignupVerification.objects.count() == 0


def test_config_endpoint_tells_the_form_whether_codes_are_needed(settings):
    cfg = APIClient().get('/tenants/signup/config/')
    assert cfg.status_code == 200 and cfg.json()['verification_required'] is True and cfg.json()['code_length'] == 6
    settings.SIGNUP_REQUIRE_VERIFICATION = False
    assert APIClient().get('/tenants/signup/config/').json()['verification_required'] is False


def test_verification_is_off_unless_the_environment_turns_it_on():
    import inspect
    import kaksha.settings as module
    assert 'default=False' in inspect.getsource(module).split('SIGNUP_REQUIRE_VERIFICATION = config(')[1].split('\n')[0]
