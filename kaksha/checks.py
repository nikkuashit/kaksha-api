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
