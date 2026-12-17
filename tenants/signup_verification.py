"""
One-time codes that prove an email address and a mobile number belong to the person signing a school up.

Flow (public, no login):
    request_code(channel, target, ip)   -> sends a 6 digit code           POST /tenants/signup/code/
    confirm_code(channel, target, code) -> returns a signed token         POST /tenants/signup/code/confirm/
    redeem(token, channel, target)      -> used by the sign-up serializer (one time)

ABUSE LIMITS. Every SMS costs money and every send can be used to harass a stranger, so a request is refused
(``CodeLimited`` -> HTTP 429 with Retry-After, or 503 for the global brakes) when ANY of these is exceeded. They are
counted from the rows in ``SignupVerification`` (durable, shared between workers) and are tunable in settings:

    per code     expires after SIGNUP_CODE_TTL_SECONDS; dies after SIGNUP_CODE_MAX_ATTEMPTS wrong guesses
    per target   one send per SIGNUP_CODE_RESEND_SECONDS; SIGNUP_CODE_TARGET_PER_HOUR / _PER_DAY
    per caller   SIGNUP_CODE_IP_PER_HOUR sends and SIGNUP_CODE_IP_TARGETS_PER_HOUR different targets (stops a script
                 that walks through a list of numbers: "SMS pumping")
    global       SIGNUP_SMS_DAILY_CAP / SIGNUP_EMAIL_DAILY_CAP, a cost brake that also limits a distributed attack
    shape        only Indian mobile numbers (no premium-rate or foreign numbers) and no throw-away email domains
    secrecy      the code is stored only as an HMAC; compared in constant time; the same wording is used for a
                 wrong, expired and used-up code so nothing is learned from the answer
"""
import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import timedelta
from types import SimpleNamespace

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.utils import timezone

from .models import SignupVerification

logger = logging.getLogger('kaksha.signup')

SALT = 'kaksha.signup-verified'
CHANNELS = ('email', 'phone')
DISPOSABLE_DOMAINS = {
    'mailinator.com', 'guerrillamail.com', '10minutemail.com', 'tempmail.com', 'temp-mail.org', 'yopmail.com',
    'trashmail.com', 'getnada.com', 'sharklasers.com', 'throwawaymail.com', 'dispostable.com', 'maildrop.cc',
}
CODE_LENGTH = 6
GENERIC_BAD_CODE = 'That code is not right or has expired. Please request a new one.'


class CodeError(Exception):
    """A refusal with a message the user can read. ``status`` is the HTTP status to answer with."""

    def __init__(self, message, status=400, retry_after=None):
        super().__init__(message)
        self.message, self.status, self.retry_after = message, status, retry_after


def _setting(name, default):
    return getattr(settings, name, default)


def verification_required():
    """Must a new school verify its email and mobile? The owner's switch in the company console wins; with no switch
    stored it follows the SIGNUP_REQUIRE_VERIFICATION environment setting (off by default)."""
    from platform_ops import settings_store
    stored = settings_store.get(settings_store.SIGNUP_VERIFICATION)
    if stored is not None and 'enabled' in stored:
        return bool(stored['enabled'])
    return bool(_setting('SIGNUP_REQUIRE_VERIFICATION', False))


# ------------------------------------------------------------------ targets


def normalise_target(channel, raw):
    """-> the canonical target ('a@b.com' or '919876543210'). Raises CodeError for anything unusable."""
    value = str(raw or '').strip()
    if channel == 'email':
        value = value.lower()
        try:
            validate_email(value)
        except DjangoValidationError:
            raise CodeError('Enter a valid email address.')
        if value.rsplit('@', 1)[1] in DISPOSABLE_DOMAINS:
            raise CodeError('Please use a permanent email address, not a temporary one.')
        return value
    if channel == 'phone':
        from notifications.hub.adapters.msg91_config import to_msisdn      # one rule for "an Indian mobile"
        msisdn = to_msisdn(value)
        if msisdn is None:
            raise CodeError('Enter a valid 10-digit Indian mobile number.')
        return msisdn
    raise CodeError('Choose email or phone.')


def display_phone(msisdn):
    """'919876543210' -> '+919876543210' (how it is stored on the account)."""
    return f'+{msisdn}'


# ------------------------------------------------------------------ hashing and tokens


def _hash(row_id, code):
    key = settings.SECRET_KEY.encode()
    return hmac.new(key, f'{row_id}:{code}'.encode(), hashlib.sha256).hexdigest()


def _new_code():
    return ''.join(secrets.choice('0123456789') for _ in range(CODE_LENGTH))


# ------------------------------------------------------------------ sending (patched in tests)


def send_email_code(email, code):
    minutes = _setting('SIGNUP_CODE_TTL_SECONDS', 600) // 60
    send_mail(
        'Your Kaksha verification code',
        f'Your Kaksha verification code is {code}.\n\nIt is valid for {minutes} minutes. '
        f'If you did not try to sign up for Kaksha, you can ignore this email.',
        getattr(settings, 'DEFAULT_FROM_EMAIL', None), [email], fail_silently=False)
    return True


def send_phone_code(msisdn, code):
    """SMS through the hub's provider (so test mode, DLT and the provider's rules all apply). True when sent."""
    from notifications.hub.adapters import get_adapter
    from notifications.hub.render import Rendered
    minutes = _setting('SIGNUP_CODE_TTL_SECONDS', 600) // 60
    body = f'{code} is your Kaksha verification code. It is valid for {minutes} minutes. Do not share it with anyone.'
    rendered = Rendered(channel='sms', language='en', template_key='kaksha_signup_otp', title='', body=body,
                        variables=[('code', code)], mapped=True)
    result = get_adapter('sms').send(SimpleNamespace(id=uuid.uuid4()), rendered, msisdn)
    if not result.ok:
        logger.warning('signup OTP SMS not sent: %s', result.error_code)
    return result.ok


# ------------------------------------------------------------------ limits


def _recent(qs, seconds):
    return qs.filter(created_at__gte=timezone.now() - timedelta(seconds=seconds))


def _check_limits(channel, target, ip, now):
    rows = SignupVerification.objects.all()
    same = rows.filter(channel=channel, target=target)
    last = same.order_by('-created_at').first()
    cooldown = _setting('SIGNUP_CODE_RESEND_SECONDS', 60)
    if last is not None and (now - last.created_at).total_seconds() < cooldown:
        wait = int(cooldown - (now - last.created_at).total_seconds()) + 1
        raise CodeError(f'A code was just sent. Please wait {wait} seconds before asking for another.', 429, wait)
    if _recent(same, 3600).count() >= _setting('SIGNUP_CODE_TARGET_PER_HOUR', 3):
        raise CodeError('Too many codes were requested for this address. Please try again in an hour.', 429, 3600)
    if _recent(same, 86400).count() >= _setting('SIGNUP_CODE_TARGET_PER_DAY', 6):
        raise CodeError('Too many codes were requested for this address today. Please try again tomorrow.', 429, 86400)
    if ip:
        mine = _recent(rows.filter(ip_address=ip), 3600)
        if mine.count() >= _setting('SIGNUP_CODE_IP_PER_HOUR', 8):
            raise CodeError('Too many codes were requested from this connection. Please try again later.', 429, 3600)
        distinct = mine.values('channel', 'target').distinct().count()
        if distinct >= _setting('SIGNUP_CODE_IP_TARGETS_PER_HOUR', 4) and not mine.filter(channel=channel, target=target).exists():
            raise CodeError('Too many different addresses were tried from this connection. Please try again later.',
                            429, 3600)
    cap = _setting('SIGNUP_SMS_DAILY_CAP' if channel == 'phone' else 'SIGNUP_EMAIL_DAILY_CAP', 0)
    if cap and _recent(rows.filter(channel=channel), 86400).count() >= cap:
        logger.error('signup %s code daily cap (%s) reached: new codes are paused', channel, cap)
        raise CodeError('Verification is busy right now. Please try again later.', 503, 3600)


# ------------------------------------------------------------------ the three steps


def request_code(channel, raw_target, ip=None):
    """Send a fresh code. Returns {'target', 'expires_in', 'resend_after'}. Raises CodeError."""
    target = normalise_target(channel, raw_target)
    if channel == 'email':
        from django.contrib.auth import get_user_model
        if get_user_model().objects.filter(email__iexact=target).exists():
            raise CodeError('A user with this email already exists. Please sign in instead.')
    now = timezone.now()
    _check_limits(channel, target, ip, now)
    code = _new_code()
    row = SignupVerification(channel=channel, target=target, ip_address=ip or None,
                             expires_at=now + timedelta(seconds=_setting('SIGNUP_CODE_TTL_SECONDS', 600)))
    row.code_hash = _hash(row.id, code)
    row.save()
    try:
        sent = send_email_code(target, code) if channel == 'email' else send_phone_code(target, code)
    except Exception:
        logger.exception('signup code could not be sent (%s)', channel)
        sent = False
    if not sent:
        row.delete()                      # nothing went out, so it must not count against the person
        raise CodeError('We could not send the code right now. Please check it and try again.', 503)
    return {'target': target, 'expires_in': _setting('SIGNUP_CODE_TTL_SECONDS', 600),
            'resend_after': _setting('SIGNUP_CODE_RESEND_SECONDS', 60)}


def confirm_code(channel, raw_target, code):
    """Check a code. Returns the signed token proving it. Raises CodeError with one generic message."""
    target = normalise_target(channel, raw_target)
    now = timezone.now()
    row = (SignupVerification.objects.filter(channel=channel, target=target, consumed_at__isnull=True,
                                             verified_at__isnull=True, expires_at__gt=now)
           .order_by('-created_at').first())
    limit = _setting('SIGNUP_CODE_MAX_ATTEMPTS', 5)
    if row is None or row.attempts >= limit:
        raise CodeError(GENERIC_BAD_CODE)
    # Count the guess BEFORE comparing, so a crash or a race can never give a free attempt.
    SignupVerification.objects.filter(pk=row.pk).update(attempts=row.attempts + 1)
    submitted = ''.join(ch for ch in str(code or '') if ch.isdigit())
    if len(submitted) != CODE_LENGTH or not hmac.compare_digest(_hash(row.id, submitted), row.code_hash):
        raise CodeError(GENERIC_BAD_CODE)
    SignupVerification.objects.filter(pk=row.pk).update(verified_at=now)
    return signing.dumps({'v': row.id.hex, 'c': channel, 't': target}, salt=SALT)


def redeem(token, channel, raw_target):
    """Validate a token for this target (checked, NOT consumed). Returns the row; raises CodeError."""
    target = normalise_target(channel, raw_target)
    try:
        data = signing.loads(token or '', salt=SALT, max_age=_setting('SIGNUP_VERIFIED_TOKEN_SECONDS', 1800))
    except signing.BadSignature:
        raise CodeError(f'Please verify your {"email address" if channel == "email" else "mobile number"} again.')
    if data.get('c') != channel or data.get('t') != target:
        raise CodeError('This verification belongs to a different address or number.')
    row = SignupVerification.objects.filter(pk=uuid.UUID(data['v']), channel=channel, target=target,
                                            verified_at__isnull=False, consumed_at__isnull=True).first()
    if row is None:
        raise CodeError(f'Please verify your {"email address" if channel == "email" else "mobile number"} again.')
    return row


def consume(rows):
    """Mark the rows used by a sign-up. Returns False if any was already used (a replayed token)."""
    now = timezone.now()
    ids = [r.pk for r in rows]
    return SignupVerification.objects.filter(pk__in=ids, consumed_at__isnull=True).update(consumed_at=now) == len(ids)
