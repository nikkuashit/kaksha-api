"""
Channel adapter interface. One adapter per channel and provider.

    send(delivery, rendered, contact) -> SendResult
    parse_status_webhook(request)     -> [StatusUpdate]
    verify_webhook(request)           -> bool   (per-provider signature check)
    estimate_cost(channel, rendered)  -> Decimal

``contact`` is the full phone/email at send time (never stored on the delivery; the delivery
keeps only a masked copy). Adapters must not log message bodies or raw provider payloads.
"""
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings

DEFAULT_COSTS = {'in_app': '0', 'push': '0', 'whatsapp': '0.35', 'sms': '0.20', 'voice': '1.00'}


@dataclass
class SendResult:
    ok: bool
    provider_id: str = ''
    error_code: str = ''
    retriable: bool = False
    skipped: bool = False        # nothing was sent and that is expected (no device, user turned it off)
    delivered: bool = False      # the adapter knows it is already delivered (in-app)


@dataclass
class StatusUpdate:
    provider: str
    provider_id: str = ''
    status: str = ''             # sent | delivered | read | failed
    error_code: str = ''
    kind: str = 'status'         # status | ack | optout
    phone: str = ''              # for kind='optout' (inbound STOP): the sender's number
    channel: str = ''            # for kind='optout': which channel ('' = every external channel)
    duration_seconds: int = 0    # voice receipts: talk time; metered in whole minutes
    digit: str = ''              # voice receipts: keypad digit pressed ('1' acknowledge, '2' talk to the school)


class ChannelAdapter:
    name = 'base'
    channel = ''
    supports_webhooks = False
    requires_approved_template = False   # True: only templates approved in MessageTemplateMap may be sent

    def send(self, delivery, rendered, contact=''):
        raise NotImplementedError

    def parse_status_webhook(self, request):
        return []

    def verify_webhook(self, request):
        return False

    def estimate_cost(self, channel, rendered=None):
        costs = {**DEFAULT_COSTS, **{k: str(v) for k, v in getattr(settings, 'NOTIFY_COSTS', {}).items()}}
        return Decimal(costs.get(channel, '0'))


def mask_contact(value):
    """'+919876543210' -> '********3210'; e-mail -> 'a***@domain'."""
    s = (value or '').strip()
    if not s:
        return ''
    if '@' in s:
        local, _, dom = s.partition('@')
        return f'{local[:1]}***@{dom}'
    return '*' * max(0, len(s) - 4) + s[-4:]
