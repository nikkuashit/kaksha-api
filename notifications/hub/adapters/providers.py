"""
External-channel providers for WhatsApp / SMS / voice.

* ConsoleProvider (dev): logs a line, never sends anything.
* MockProvider (tests): records every send; per-channel behaviour can be scripted.
* Real aggregator adapters arrive in Wave 2 (see HUB.md "How to add a provider").
"""
import hashlib
import hmac
import itertools
import json
import logging

from django.conf import settings

from .base import ChannelAdapter, SendResult, StatusUpdate, mask_contact

logger = logging.getLogger('kaksha.notify')
_ids = itertools.count(1)


class ConsoleProvider(ChannelAdapter):
    name = 'console'

    def __init__(self, channel):
        self.channel = channel

    def send(self, delivery, rendered, contact=''):
        line = f'[notify:{self.channel}] to={mask_contact(contact)} template={rendered.template_name} ' \
               f'delivery={delivery.id}'
        if getattr(settings, 'DEBUG', False):
            line += f' body={rendered.body!r}'
        logger.info(line)
        return SendResult(True, provider_id=f'console-{next(_ids)}')


class MockProvider(ChannelAdapter):
    """Test double. ``MockProvider.sent`` records sends (full contact kept in memory only).

    behavior[channel] is 'ok' (default), 'fail' (non-retriable), 'retry' (retriable) or
    'exception'. Status changes are simulated by posting to the webhook, or by
    ``engine.apply_status_update(StatusUpdate(...))``.
    """
    name = 'mock'
    supports_webhooks = True
    sent = []
    behavior = {}

    def __init__(self, channel):
        self.channel = channel

    @classmethod
    def reset(cls):
        cls.sent = []
        cls.behavior = {}

    @classmethod
    def secret(cls):
        return getattr(settings, 'NOTIFY_MOCK_WEBHOOK_SECRET', 'mock-secret')

    @classmethod
    def sign(cls, body: bytes):
        return hmac.new(cls.secret().encode(), body, hashlib.sha256).hexdigest()

    def send(self, delivery, rendered, contact=''):
        mode = self.behavior.get(self.channel, 'ok')
        if mode == 'exception':
            raise RuntimeError('mock provider exploded')
        pid = f'mock-{next(_ids)}'
        self.sent.append({'channel': self.channel, 'to': contact, 'delivery_id': str(delivery.id),
                          'template_key': rendered.template_key, 'template_name': rendered.template_name,
                          'language': rendered.language, 'body': rendered.body, 'title': rendered.title,
                          'provider_id': pid, 'ok': mode == 'ok'})
        if mode == 'ok':
            return SendResult(True, provider_id=pid)
        return SendResult(False, error_code='mock_failure', retriable=(mode == 'retry'))

    def verify_webhook(self, request):
        sig = request.headers.get('X-Mock-Signature', '')
        return bool(sig) and hmac.compare_digest(sig, self.sign(request.body))

    def parse_status_webhook(self, request):
        try:
            data = json.loads(request.body or b'{}')
        except ValueError:
            return []
        out = []
        for item in data.get('updates', []):
            out.append(StatusUpdate(
                provider=self.name, provider_id=str(item.get('provider_id', ''))[:120],
                status=str(item.get('status', ''))[:20], error_code=str(item.get('error_code', ''))[:40],
                kind=str(item.get('kind', 'status'))[:10], phone=str(item.get('phone', ''))[:20],
                channel=str(item.get('channel', ''))[:10]))
        return out


PROVIDERS = {'console': ConsoleProvider, 'mock': MockProvider}


def register_provider(name, cls):
    """Wave 2: ``register_provider('aggregator', AggregatorProvider)`` where cls(channel) is an adapter."""
    PROVIDERS[name] = cls
