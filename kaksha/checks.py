"""Deployment checks for secrets that default to an empty string."""
from django.conf import settings
from django.core.checks import Error, Tags, register

REQUIRED_IN_PRODUCTION = {
    'RAZORPAY_WEBHOOK_SECRET': 'kaksha.E001',
    'WHATSAPP_WEBHOOK_VERIFY_TOKEN': 'kaksha.E002',
}


@register(Tags.security, deploy=True)
def required_secrets_check(app_configs, **kwargs):
    errors = []
    if settings.DEBUG:
        return errors
    for name, check_id in REQUIRED_IN_PRODUCTION.items():
        if not getattr(settings, name, ''):
            errors.append(Error(f'{name} must be set when DEBUG is False.', id=check_id))
    return errors


# ---- Deploy-only checks for database and email --------------------------------
_CONSOLE_EMAIL_BACKENDS = (
    'django.core.mail.backends.console.EmailBackend',
    'django.core.mail.backends.locmem.EmailBackend',
    'django.core.mail.backends.dummy.EmailBackend',
    'django.core.mail.backends.filebased.EmailBackend',
)


@register(Tags.security, deploy=True)
def database_and_email_check(app_configs, **kwargs):
    from django.core.checks import Warning
    messages = []
    if settings.DEBUG:
        return messages
    engine = settings.DATABASES['default']['ENGINE']
    if engine.endswith('sqlite3'):
        messages.append(Warning(
            'The database is SQLite.',
            hint='Fine for a small single-server install (cPanel). For more load set '
                 'DB_ENGINE=mysql or postgres and the DB_* variables, and keep backups.',
            id='kaksha.W003',
        ))
    backend = getattr(settings, 'EMAIL_BACKEND', '')
    if backend in _CONSOLE_EMAIL_BACKENDS:
        messages.append(Error(
            f'EMAIL_BACKEND is {backend}: emails (password resets) are never delivered.',
            hint='Remove EMAIL_BACKEND from .env to use SMTP and set EMAIL_HOST, EMAIL_PORT, '
                 'EMAIL_HOST_USER, EMAIL_HOST_PASSWORD, EMAIL_USE_TLS, DEFAULT_FROM_EMAIL.',
            id='kaksha.E003',
        ))
    elif backend.endswith('smtp.EmailBackend') and not getattr(settings, 'EMAIL_HOST', ''):
        messages.append(Warning(
            'EMAIL_HOST is empty: outgoing email will fail.',
            hint='Set EMAIL_HOST (and EMAIL_HOST_USER / EMAIL_HOST_PASSWORD) in .env.',
            id='kaksha.W004',
        ))
    return messages
