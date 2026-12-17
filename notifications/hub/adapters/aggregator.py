"""
Aggregator adapter for WhatsApp, SMS and voice on MSG91 (``NOTIFY_PROVIDER=msg91``).

This file is only the HTTP layer and the safety rules; every URL, header name, payload shape and
response/webhook shape is in ``msg91_config`` (pure functions). To use another aggregator, write
another class like this one against its own config module and ``register_provider`` it.

Safety rules (all tested):
* test mode (``NOTIFY_PROVIDER_TEST_MODE``, ON by default): only numbers in ``NOTIFY_TEST_NUMBERS`` are ever
  contacted; every other number is skipped with ``test_mode_blocked`` BEFORE any request is built.
* only templates approved in ``MessageTemplateMap`` are sent (the engine renders with that gate);
* the auth key, phone numbers, message text and raw provider responses are never logged or stored;
* HTTP: timeouts, retries only on 5xx / timeouts, 4xx never retried.
"""
import hashlib
import hmac
import json
import logging
import time
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings

from . import msg91_config as cfg
from .base import ChannelAdapter, SendResult, StatusUpdate, mask_contact

logger = logging.getLogger('kaksha.notify')

CONNECT_TIMEOUT = 5
_sleep = time.sleep          # patched in tests


def _setting(name, default=''):
    return getattr(settings, name, default)


def _decimal(value, default):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def is_test_mode():
    return bool(_setting('NOTIFY_PROVIDER_TEST_MODE', True))


def whitelist():
    """Whitelist as normalised msisdns (invalid entries are dropped)."""
    return {m for m in (cfg.to_msisdn(n) for n in (_setting('NOTIFY_TEST_NUMBERS', []) or [])) if m}


def missing_config(channel):
    """Names of the settings this channel still needs (empty = ready). Names only, never values."""
    need = ['MSG91_AUTH_KEY']
    if channel == 'sms':
        need += ['MSG91_SENDER_ID']
    elif channel == 'whatsapp':
        need += ['MSG91_WHATSAPP_NUMBER']
    elif channel == 'voice':
        need += ['MSG91_VOICE_CALLER_ID']
    return [n for n in need if not _setting(n)]


class Msg91Provider(ChannelAdapter):
    name = 'msg91'
    supports_webhooks = True
    requires_approved_template = True

    def __init__(self, channel):
        self.channel = channel

    # ------------------------------------------------------------------ cost (rupees; voice = ONE minute)

    def estimate_cost(self, channel, rendered=None):
        if channel == 'whatsapp':
            return _decimal(_setting('NOTIFY_COST_WHATSAPP', '0.35'), '0.35')
        if channel == 'sms':
            return _decimal(_setting('NOTIFY_COST_SMS', '0.20'), '0.20')
        if channel == 'voice':
            return _decimal(_setting('NOTIFY_COST_VOICE_PER_MIN', '1.00'), '1.00')
        return Decimal('0')

    @staticmethod
    def voice_cost_per_minute():
        return _decimal(_setting('NOTIFY_COST_VOICE_PER_MIN', '1.00'), '1.00')

    # ------------------------------------------------------------------ sending

    def build_request(self, rendered, msisdn):
        """-> (Request, None) or (None, error_code). Pure apart from reading settings."""
        values = [v for _, v in rendered.variables]
        key = _setting('MSG91_AUTH_KEY')
        if self.channel == 'sms':
            if not rendered.provider_template_id:
                return None, 'no_template'
            return cfg.build_sms_request(msisdn, rendered.provider_template_id, values, auth_key=key,
                                         sender_id=_setting('MSG91_SENDER_ID')), None
        if self.channel == 'whatsapp':
            if not rendered.provider_template_name:
                return None, 'no_template'
            return cfg.build_whatsapp_request(
                msisdn, rendered.provider_template_name, rendered.language, values, auth_key=key,
                integrated_number=_setting('MSG91_WHATSAPP_NUMBER')), None
        if self.channel == 'voice':
            if not rendered.body:
                return None, 'no_template'
            return cfg.build_voice_request(
                msisdn, rendered.body, rendered.language, auth_key=key, caller_id=_setting('MSG91_VOICE_CALLER_ID'),
                dlt_entity_id=_setting('MSG91_DLT_ENTITY_ID'), dlt_template_id=rendered.dlt_template_id), None
        return None, 'bad_channel'

    def send(self, delivery, rendered, contact=''):
        msisdn = cfg.to_msisdn(contact)
        if msisdn is None:
            return SendResult(False, error_code='invalid_phone')
        if is_test_mode() and msisdn not in whitelist():
            logger.warning('msg91 test mode: %s to %s not sent (not in NOTIFY_TEST_NUMBERS)', self.channel,
                           mask_contact(msisdn))
            return SendResult(False, error_code='test_mode_blocked', skipped=True)
        if missing_config(self.channel):
            logger.error('msg91 %s not configured, missing: %s', self.channel, ','.join(missing_config(self.channel)))
            return SendResult(False, error_code='not_configured')
        request, err = self.build_request(rendered, msisdn)
        if request is None:
            return SendResult(False, error_code=err)
        parsed = self._execute(request, getattr(delivery, 'id', ''))
        return SendResult(parsed.ok, provider_id=parsed.provider_id, error_code=parsed.error_code,
                          retriable=parsed.retriable)

    def _execute(self, request, delivery_id):
        """HTTP with timeouts; retry only on timeouts / connection errors / 5xx (never on 4xx)."""
        attempts = max(1, int(_setting('MSG91_HTTP_MAX_ATTEMPTS', 2) or 1))
        timeout = (CONNECT_TIMEOUT, int(_setting('MSG91_HTTP_TIMEOUT', 15) or 15))
        parsed = cfg.Parsed(False, error_code='http_error')
        for attempt in range(1, attempts + 1):
            try:
                resp = requests.post(request.url, json=request.json, headers=request.headers, timeout=timeout)
            except (requests.Timeout, requests.ConnectionError) as exc:
                code = 'timeout' if isinstance(exc, requests.Timeout) else 'connection_error'
                parsed = cfg.Parsed(False, error_code=code, retriable=True)
            except requests.RequestException:
                return cfg.Parsed(False, error_code='http_error', retriable=False)
            else:
                try:
                    body = resp.json()
                except ValueError:
                    body = None
                parsed = cfg.parse_send_response(resp.status_code, body)
                if parsed.ok or not parsed.retriable or resp.status_code < 500:
                    return self._done(parsed, resp.status_code, delivery_id)
            if attempt < attempts:
                _sleep(min(2.0, 0.5 * attempt))
        return self._done(parsed, None, delivery_id)

    def _done(self, parsed, status_code, delivery_id):
        if not parsed.ok:
            logger.warning('msg91 %s send failed: http=%s code=%s retriable=%s delivery=%s', self.channel,
                           status_code, parsed.error_code, parsed.retriable, delivery_id)
        return parsed

    # ------------------------------------------------------------------ webhooks

    def verify_webhook(self, request):
        secret = _setting('MSG91_WEBHOOK_SECRET')
        if not secret:
            return False                       # never open when unconfigured
        sent = request.headers.get(cfg.WEBHOOK_SECRET_HEADER, '')
        if sent and hmac.compare_digest(sent.encode(), secret.encode()):
            return True
        sig = request.headers.get(cfg.WEBHOOK_SIGNATURE_HEADER, '')
        if sig:
            expect = hmac.new(secret.encode(), request.body, hashlib.sha256).hexdigest()
            return hmac.compare_digest(sig.strip().lower().encode(), expect.encode())
        return False

    def parse_status_webhook(self, request):
        try:
            payload = json.loads(request.body or b'null')
        except ValueError:
            return []
        return [StatusUpdate(provider=self.name, provider_id=u['provider_id'], status=u['status'],
                             error_code=u['error_code'], kind=u['kind'], phone=u['phone'], channel=u['channel'],
                             duration_seconds=u['duration_seconds'], digit=u['digit'])
                for u in cfg.parse_webhook(payload)]
