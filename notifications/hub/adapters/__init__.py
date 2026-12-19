from django.conf import settings

from .base import ChannelAdapter, SendResult, StatusUpdate, mask_contact  # noqa: F401
from .internal import InAppAdapter, PushAdapter
from .aggregator import Msg91Provider  # noqa: F401
from .twilio_adapter import TwilioProvider  # noqa: F401
from .providers import PROVIDERS, ConsoleProvider, MockProvider, register_provider  # noqa: F401

register_provider('msg91', Msg91Provider)
register_provider('twilio', TwilioProvider)


def provider_name():
    return getattr(settings, 'NOTIFY_PROVIDER', 'console') or 'console'


def get_adapter(channel):
    """The adapter for a channel. in_app/push are always internal; the rest follow NOTIFY_PROVIDER."""
    if channel == 'in_app':
        return InAppAdapter()
    if channel == 'push':
        return PushAdapter()
    cls = PROVIDERS.get(provider_name())
    if cls is None:
        raise LookupError(f'NOTIFY_PROVIDER={provider_name()!r} is not registered')
    return cls(channel)


def get_provider_for_webhook(name):
    """Adapter class for /webhooks/<name>/ or None (unknown provider or no webhook support)."""
    cls = PROVIDERS.get(name)
    if cls is None or not getattr(cls, 'supports_webhooks', False):
        return None
    return cls('whatsapp')
