"""Can the platform really deliver what a switch promises? Shown to the owner before a switch is allowed on."""
from django.conf import settings


def _check(key, label, ok, detail=''):
    return {'key': key, 'label': label, 'ok': bool(ok), 'detail': detail}


def signup_readiness():
    """Checks that must pass before sign-up verification codes can be required of every new school."""
    host, user = getattr(settings, 'EMAIL_HOST', ''), getattr(settings, 'EMAIL_HOST_USER', '')
    backend = getattr(settings, 'EMAIL_BACKEND', '')
    email_missing = [n for n, v in (('EMAIL_HOST', host), ('EMAIL_HOST_USER', user),
                                    ('EMAIL_HOST_PASSWORD', getattr(settings, 'EMAIL_HOST_PASSWORD', ''))) if not v]
    email_ok = backend.endswith('smtp.EmailBackend') and not email_missing
    email_detail = '' if email_ok else (
        f'Missing: {", ".join(email_missing)}.' if email_missing else 'The email backend is not SMTP.')

    provider = getattr(settings, 'NOTIFY_PROVIDER', 'console')
    sms_detail, sms_ok = '', False
    if provider not in ('twilio', 'msg91'):
        sms_detail = f'The messaging provider is "{provider}": nothing real is sent. Set NOTIFY_PROVIDER to twilio.'
    elif getattr(settings, 'NOTIFY_PROVIDER_TEST_MODE', True):
        sms_detail = 'Test mode is on: SMS goes only to the whitelisted test numbers. Set NOTIFY_PROVIDER_TEST_MODE=False.'
    else:
        if provider == 'twilio':
            from notifications.hub.adapters import twilio_adapter as adapter
        else:
            from notifications.hub.adapters import aggregator as adapter
        missing = adapter.missing_config('sms')
        sms_ok = not missing
        sms_detail = '' if sms_ok else f'Missing settings: {", ".join(missing)}.'
    return [
        _check('email', 'Email can be sent', email_ok, email_detail),
        _check('sms', 'SMS goes to real phones (test mode off, provider set up)', sms_ok, sms_detail),
    ]
