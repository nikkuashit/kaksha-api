"""
Compact signed acknowledgement tokens for links in WhatsApp/SMS (38 characters):

    <22 chars delivery id><4 chars expiry day, base36><12 chars HMAC>

Signed with the project secret (salted_hmac), expiring, and one-time: the engine refuses a
token whose delivery/event is already acknowledged.
"""
import base64
import uuid
from datetime import timedelta

from django.conf import settings
from django.utils.crypto import constant_time_compare, salted_hmac

SALT = 'kaksha.notifications.hub.ack'
DEFAULT_DAYS = 3
_B36 = '0123456789abcdefghijklmnopqrstuvwxyz'


def _b36(n, width=4):
    s = ''
    while n:
        n, r = divmod(n, 36)
        s = _B36[r] + s
    return s.rjust(width, '0')


def _sig(body):
    digest = salted_hmac(SALT, body).digest()[:9]
    return base64.urlsafe_b64encode(digest).decode().rstrip('=')


def make_token(delivery_id, now, days=DEFAULT_DAYS):
    raw = base64.urlsafe_b64encode(uuid.UUID(str(delivery_id)).bytes).decode().rstrip('=')
    body = raw + _b36((now + timedelta(days=days)).date().toordinal())
    return body + _sig(body)


def read_token(token, now):
    """-> (delivery_id or None, 'ok' | 'expired' | 'invalid')"""
    token = (token or '').strip()
    if len(token) != 38:
        return None, 'invalid'
    body, sig = token[:26], token[26:]
    if not constant_time_compare(sig, _sig(body)):
        return None, 'invalid'
    try:
        did = uuid.UUID(bytes=base64.urlsafe_b64decode(body[:22] + '=='))
        expiry = int(body[22:], 36)
    except Exception:
        return None, 'invalid'
    if now.date().toordinal() > expiry:
        return did, 'expired'
    return did, 'ok'


def ack_url(token):
    base = (getattr(settings, 'NOTIFY_ACK_BASE_URL', '') or '').rstrip('/')
    return f'{base}/notifications/hub/ack/{token}/' if base else f'/notifications/hub/ack/{token}/'
