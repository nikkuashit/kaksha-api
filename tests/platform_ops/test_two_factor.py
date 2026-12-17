"""Two-factor sign-in for the company console."""
import time
from io import StringIO

import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from platform_ops import twofactor as tf
from platform_ops.models import TwoFactor
from tests.platform_ops.test_platform_console import ROLES, bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
SETUP, ENABLE, VERIFY, STATUS, TEAM, ME = ('/platform/2fa/setup/', '/platform/2fa/enable/', '/platform/2fa/verify/',
                                           '/platform/2fa/', '/platform/team/', '/platform/me/')
RFC_SECRET = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'          # base32 of the RFC 6238 test key "12345678901234567890"


@pytest.fixture(autouse=True)
def on(settings):
    settings.PLATFORM_REQUIRE_2FA = True


def now_step():
    return int(time.time() // tf.STEP)


def enrolled(user):
    """-> (client with a valid step-up token, secret, recovery codes) for a user who finished setup."""
    c = bearer(user)
    secret = c.post(SETUP).json()['secret']
    out = c.post(ENABLE, {'code': tf.code_at(secret, now_step())}, format='json').json()
    c.credentials(HTTP_AUTHORIZATION=c._credentials['HTTP_AUTHORIZATION'], HTTP_X_PLATFORM_2FA=out['token'])
    return c, secret, out['recovery_codes']


# ------------------------------------------------------------------ the algorithm


@pytest.mark.parametrize('seconds,expected', [(59, '287082'), (1111111109, '081804'), (1111111111, '050471'),
                                              (1234567890, '005924'), (2000000000, '279037')])
def test_matches_the_official_rfc6238_test_values(seconds, expected):
    assert tf.code_at(RFC_SECRET, seconds // 30) == expected


def test_a_code_is_accepted_one_step_either_side_but_not_further_and_not_twice():
    step = 1000
    now = step * 30 + 5
    assert tf.match_step(RFC_SECRET, tf.code_at(RFC_SECRET, step), now=now) == step
    assert tf.match_step(RFC_SECRET, tf.code_at(RFC_SECRET, step - 1), now=now) == step - 1
    assert tf.match_step(RFC_SECRET, tf.code_at(RFC_SECRET, step + 1), now=now) == step + 1
    assert tf.match_step(RFC_SECRET, tf.code_at(RFC_SECRET, step - 2), now=now) is None
    assert tf.match_step(RFC_SECRET, tf.code_at(RFC_SECRET, step), now=now, after=step) is None     # a replay
    for junk in ('', None, '12345', '1234567', 'abcdef'):
        assert tf.match_step(RFC_SECRET, junk, now=now) is None
    assert tf.match_step(RFC_SECRET, ' 287 082 '.replace('287 082', tf.code_at(RFC_SECRET, step)), now=now) == step


# ------------------------------------------------------------------ setup and first sign-in


def test_the_console_asks_for_a_second_step_before_anything_but_the_gate(owner):
    c = bearer(owner)
    me = c.get(ME).json()
    assert me['two_factor'] == {'required': True, 'enabled': False, 'verified': False}
    for path in (TEAM, '/platform/settings/'):
        r = c.get(path)
        assert r.status_code == 403 and r.json()['code'] == 'two_factor_required', path


def test_setup_gives_a_qr_and_a_key_and_nothing_is_on_until_a_code_is_proved(owner):
    c = bearer(owner)
    out = c.post(SETUP).json()
    assert len(out['secret']) == 32 and out['otpauth_url'].startswith('otpauth://totp/Kaksha%3Aboss?secret=' + out['secret'])
    assert out['qr'].startswith('data:image/png;base64,')
    assert c.get(STATUS).json()['enabled'] is False
    bad = c.post(ENABLE, {'code': '000000' if tf.code_at(out['secret'], now_step()) != '000000' else '111111'}, format='json')
    assert bad.status_code == 400 and c.get(STATUS).json()['enabled'] is False
    assert c.post(ENABLE, {}, format='json').status_code == 400


def test_enabling_returns_recovery_codes_once_and_a_working_token(owner):
    c, secret, codes = enrolled(owner)
    assert len(codes) == 8 and len(set(codes)) == 8 and all(len(x) == 11 and x[5] == '-' for x in codes)
    assert c.get(TEAM).status_code == 200
    me = c.get(ME).json()['two_factor']
    assert me == {'required': True, 'enabled': True, 'verified': True}
    assert APIClient().get(STATUS).status_code in (401, 403)


def test_without_the_token_a_signed_in_person_is_stopped_again_until_they_pass_the_code(owner):
    _, secret, _ = enrolled(owner)
    fresh = bearer(owner)                                           # a new browser session: no token yet
    assert fresh.get(TEAM).json()['code'] == 'two_factor_required'
    assert fresh.get(ME).json()['two_factor'] == {'required': True, 'enabled': True, 'verified': False}
    r = fresh.post(VERIFY, {'code': tf.code_at(secret, now_step() + 1)}, format='json')   # the next step: not a replay
    assert r.status_code == 200
    fresh.credentials(HTTP_AUTHORIZATION=fresh._credentials['HTTP_AUTHORIZATION'], HTTP_X_PLATFORM_2FA=r.json()['token'])
    assert fresh.get(TEAM).status_code == 200


def test_a_code_cannot_be_used_twice(owner):
    _, secret, _ = enrolled(owner)
    code = tf.code_at(secret, now_step() + 1)
    assert bearer(owner).post(VERIFY, {'code': code}, format='json').status_code == 200
    assert bearer(owner).post(VERIFY, {'code': code}, format='json').status_code == 400


def test_setup_cannot_replace_a_working_authenticator(owner):
    c, _, _ = enrolled(owner)
    assert c.post(SETUP).status_code == 409


def test_unconfirmed_setup_can_be_restarted_with_a_new_secret(owner):
    c = bearer(owner)
    first = c.post(SETUP).json()['secret']
    assert c.post(SETUP).json()['secret'] != first and TwoFactor.objects.count() == 1


# ------------------------------------------------------------------ recovery codes, lockout


def test_a_recovery_code_works_once(owner):
    _, _, codes = enrolled(owner)
    c = bearer(owner)
    r = c.post(VERIFY, {'recovery_code': codes[0].upper()}, format='json')            # case does not matter
    assert r.status_code == 200 and r.json()['recovery_codes_left'] == 7
    assert bearer(owner).post(VERIFY, {'recovery_code': codes[0]}, format='json').status_code == 400
    assert bearer(owner).post(VERIFY, {'recovery_code': codes[1]}, format='json').json()['recovery_codes_left'] == 6


def test_five_wrong_codes_lock_it_for_a_while_even_for_the_right_code(owner):
    _, secret, _ = enrolled(owner)
    c = bearer(owner)
    for _ in range(tf.MAX_FAILURES):
        assert c.post(VERIFY, {'code': '000000'}, format='json').status_code == 400
    locked = c.post(VERIFY, {'code': tf.code_at(secret, now_step() + 1)}, format='json')
    assert locked.status_code == 429 and locked['Retry-After']
    TwoFactor.objects.update(locked_until=None)
    assert c.post(VERIFY, {'code': tf.code_at(secret, now_step() + 1)}, format='json').status_code == 200


# ------------------------------------------------------------------ the token


def test_a_token_belongs_to_one_person(owner):
    c, _, _ = enrolled(owner)
    token = c._credentials['HTTP_X_PLATFORM_2FA']
    other = make_member('sales', 'sally')
    sally = bearer(other)
    sally.credentials(HTTP_AUTHORIZATION=sally._credentials['HTTP_AUTHORIZATION'], HTTP_X_PLATFORM_2FA=token)
    assert sally.get(ME).json()['two_factor']['verified'] is False


def test_a_forged_or_expired_token_is_refused(owner, settings):
    c, _, _ = enrolled(owner)
    good = c._credentials['HTTP_X_PLATFORM_2FA']
    for bad in ('nonsense', good[:-3] + 'abc', ''):
        c.credentials(HTTP_AUTHORIZATION=c._credentials['HTTP_AUTHORIZATION'], HTTP_X_PLATFORM_2FA=bad)
        assert c.get(TEAM).status_code == 403
    c.credentials(HTTP_AUTHORIZATION=c._credentials['HTTP_AUTHORIZATION'], HTTP_X_PLATFORM_2FA=good)
    assert c.get(TEAM).status_code == 200
    settings.PLATFORM_2FA_SESSION_SECONDS = -1
    assert c.get(TEAM).status_code == 403


def test_resetting_two_factor_ends_every_old_session(owner):
    sally = make_member('support', 'sally')
    sc, _, _ = enrolled(sally)
    assert sc.get(ME).json()['two_factor']['verified'] is True
    r = bearer(owner)
    r.credentials(HTTP_AUTHORIZATION=r._credentials['HTTP_AUTHORIZATION'])
    owner_c, _, _ = enrolled(owner)
    out = owner_c.post(f'{TEAM}{sally.platform_member.id}/reset-2fa/')
    assert out.status_code == 200 and out.json()['two_factor_reset'] is True
    assert sc.get(ME).json()['two_factor'] == {'required': True, 'enabled': False, 'verified': False}
    assert not TwoFactor.objects.filter(user=sally).exists()


def test_only_the_owner_can_reset_somebody_elses(owner):
    sally, bob = make_member('support', 'sally'), make_member('sales', 'bob')
    bc, _, _ = enrolled(bob)
    assert bc.post(f'{TEAM}{sally.platform_member.id}/reset-2fa/').status_code == 403


def test_the_team_list_says_who_has_it_on(owner):
    sally = make_member('support', 'sally')
    enrolled(sally)
    oc, _, _ = enrolled(owner)
    rows = {r['username']: r['two_factor'] for r in oc.get(TEAM).json()['results']}
    assert rows == {'boss': True, 'sally': True}


# ------------------------------------------------------------------ storage and edges


def test_the_secret_and_recovery_codes_are_not_stored_in_the_clear(owner):
    c, secret, codes = enrolled(owner)
    row = TwoFactor.objects.get()
    assert secret not in row.secret_encrypted and tf.decrypt(row.secret_encrypted) == secret
    stored = str(row.recovery_hashes)
    assert all(code not in stored for code in codes) and len(row.recovery_hashes) == 8


def test_the_emergency_command_resets_a_user(owner):
    enrolled(owner)
    out = StringIO()
    call_command('reset_platform_2fa', 'boss', stdout=out)
    assert 'reset for boss' in out.getvalue() and not TwoFactor.objects.exists()
    call_command('reset_platform_2fa', 'boss', stdout=out)
    assert 'no two-factor' in out.getvalue()


def test_school_users_cannot_use_the_second_step_endpoints(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    for method, path in (('get', STATUS), ('post', SETUP), ('post', ENABLE), ('post', VERIFY)):
        assert getattr(c, method)(path).status_code == 403


def test_the_requirement_can_be_switched_off(owner, settings):
    settings.PLATFORM_REQUIRE_2FA = False
    assert bearer(owner).get(TEAM).status_code == 200
    assert bearer(owner).get(ME).json()['two_factor']['required'] is False
