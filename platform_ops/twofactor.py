"""
Two-factor sign-in for the company console: a 6-digit code from an authenticator app (RFC 6238 TOTP), or one of 8
one-time recovery codes. Written without extra libraries.

* The secret is stored ENCRYPTED (Fernet, key derived from SECRET_KEY), recovery codes only as hashes.
* A code works once (the time step is remembered), within one step either side of now.
* 5 wrong tries lock the account's 2FA for 5 minutes.
* Passing it gives a signed step-up token (12 hours) that the browser sends as ``X-Platform-2FA``. The token is tied
  to the person AND to the current secret, so resetting someone's 2FA ends every session of theirs at once.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.core import signing
from django.utils import timezone

STEP = 30
DIGITS = 6
WINDOW = 1
MAX_FAILURES = 5
LOCK_SECONDS = 300
RECOVERY_CODES = 8
SALT = 'kaksha.platform-2fa'
HEADER = 'HTTP_X_PLATFORM_2FA'
ISSUER = 'Kaksha'


def required():
    return bool(getattr(settings, 'PLATFORM_REQUIRE_2FA', True))


# ------------------------------------------------------------------ the algorithm


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret, step):
    key = base64.b32decode(secret)
    digest = hmac.new(key, struct.pack('>Q', step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f'{value % 10 ** DIGITS:0{DIGITS}d}'


def match_step(secret, code, now=None, after=0):
    """The time step the code belongs to (within the window and newer than ``after``), else None."""
    submitted = ''.join(ch for ch in str(code or '') if ch.isdigit())
    if len(submitted) != DIGITS:
        return None
    current = int((now if now is not None else time.time()) // STEP)
    found = None
    for step in range(current - WINDOW, current + WINDOW + 1):          # compare all, do not stop at the first
        if hmac.compare_digest(code_at(secret, step), submitted) and step > after:
            found = step
    return found


def otpauth_url(secret, username):
    label = quote(f'{ISSUER}:{username}')
    return f'otpauth://totp/{label}?secret={secret}&issuer={ISSUER}&digits={DIGITS}&period={STEP}'


def qr_data_url(url):
    from fees.verification import qr_png            # one QR routine for the project
    return 'data:image/png;base64,' + base64.b64encode(qr_png(url, box_size=6)).decode()


# ------------------------------------------------------------------ storage helpers


def _fernet():
    from cryptography.fernet import Fernet
    key = base64.urlsafe_b64encode(hashlib.sha256(f'platform-2fa:{settings.SECRET_KEY}'.encode()).digest())
    return Fernet(key)


def encrypt(secret):
    return _fernet().encrypt(secret.encode()).decode()


def decrypt(token):
    return _fernet().decrypt(token.encode()).decode()


def _hash(code):
    return hmac.new(settings.SECRET_KEY.encode(), f'recovery:{code}'.encode(), hashlib.sha256).hexdigest()


def new_recovery_codes():
    """-> (plain codes shown once, their hashes to store)."""
    alphabet = 'abcdefghjkmnpqrstuvwxyz23456789'
    plain = [''.join(secrets.choice(alphabet) for _ in range(5)) + '-' + ''.join(secrets.choice(alphabet) for _ in range(5))
             for _ in range(RECOVERY_CODES)]
    return plain, [_hash(c) for c in plain]


def use_recovery_code(factor, code):
    """True (and the code is spent) if ``code`` is one of this person's unused recovery codes."""
    candidate = _hash(str(code or '').strip().lower())
    for stored in list(factor.recovery_hashes or []):
        if hmac.compare_digest(stored, candidate):
            factor.recovery_hashes = [h for h in factor.recovery_hashes if h != stored]
            return True
    return False


# ------------------------------------------------------------------ step-up token


def issue_token(user, factor):
    return signing.dumps({'u': user.pk, 'f': int(factor.confirmed_at.timestamp())}, salt=SALT)


def verified_token(user, token):
    """Is ``token`` a valid step-up token for this person?"""
    if not token or user is None:
        return False
    try:
        data = signing.loads(token, salt=SALT, max_age=getattr(settings, 'PLATFORM_2FA_SESSION_SECONDS', 43200))
    except signing.BadSignature:
        return False
    factor = getattr(user, 'two_factor', None)
    return bool(factor is not None and factor.confirmed_at is not None and data.get('u') == user.pk
                and data.get('f') == int(factor.confirmed_at.timestamp()))


def verified(request):
    """Did this request come with a valid step-up token for the signed-in person?"""
    return verified_token(request.user, request.META.get(HEADER, ''))


def locked(factor):
    return bool(factor.locked_until and factor.locked_until > timezone.now())


def register_failure(factor):
    factor.failed_attempts += 1
    if factor.failed_attempts >= MAX_FAILURES:
        factor.locked_until = timezone.now() + timedelta(seconds=LOCK_SECONDS)
        factor.failed_attempts = 0
    factor.save(update_fields=['failed_attempts', 'locked_until'])
