"""
Aggregator adapter for WhatsApp, SMS and voice on Twilio (``NOTIFY_PROVIDER=twilio``).

Only the HTTP layer and the safety rules are here; every URL, form field, TwiML string and response/webhook
shape is in ``twilio_config`` (pure functions). Same safety rules as the MSG91 adapter (all tested):

* test mode (``NOTIFY_PROVIDER_TEST_MODE``, ON by default): only numbers in ``NOTIFY_TEST_NUMBERS`` are ever
  contacted; every other number is skipped with ``test_mode_blocked`` BEFORE any request is built;
* WhatsApp sends only approved templates (``MessageTemplateMap.provider_template_id`` holds the Content SID,
  ``HX...``); SMS sends the rendered text, which must equal the DLT-registered template text;
* the auth token, phone numbers, message text and raw provider responses are never logged or stored;
* HTTP: timeouts, retries only on 5xx / timeouts, 4xx never retried;
* webhooks are accepted only with a valid ``X-Twilio-Signature`` (never open when the token is unset).
"""
import logging
import time
from decimal import Decimal

import requests

from . import twilio_config as cfg
from .aggregator import _decimal, _setting, is_test_mode, whitelist
from .base import ChannelAdapter, SendResult, StatusUpdate, mask_contact

logger = logging.getLogger('kaksha.notify')

CONNECT_TIMEOUT = 5
WEBHOOK_PATH = '/notifications/hub/webhooks/twilio/'
_sleep = time.sleep          # patched in tests


def webhook_base():
    """Public origin Twilio calls back on (it signs the exact URL, so this must match what Twilio is given)."""
    return (_setting('TWILIO_WEBHOOK_BASE_URL') or _setting('NOTIFY_ACK_BASE_URL') or '').rstrip('/')


def missing_config(channel):
    """Names of the settings this channel still needs (empty = ready). Names only, never values."""
    need = ['TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN']
    if channel == 'sms':
        if not (_setting('TWILIO_SMS_FROM') or _setting('TWILIO_MESSAGING_SERVICE_SID')):
            need.append('TWILIO_SMS_FROM')
    elif channel == 'whatsapp':
        need.append('TWILIO_WHATSAPP_FROM')
    elif channel == 'voice':
        need.append('TWILIO_VOICE_FROM')
        if not webhook_base():
            need.append('TWILIO_WEBHOOK_BASE_URL')      # the keypad (<Gather>) answer comes back here
    return [n for n in need if not _setting(n)]


class TwilioProvider(ChannelAdapter):
    name = 'twilio'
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

    def build_request(self, rendered, e164):
        """-> (Request, None) or (None, error_code). Pure apart from reading settings."""
        sid, token = _setting('TWILIO_ACCOUNT_SID'), _setting('TWILIO_AUTH_TOKEN')
        base = webhook_base()
        callback = f'{base}{WEBHOOK_PATH}' if base else ''
        if self.channel == 'sms':
            if not rendered.body:
                return None, 'no_template'
            return cfg.build_sms_request(
                e164, rendered.body, account_sid=sid, auth_token=token, sms_from=_setting('TWILIO_SMS_FROM'),
                messaging_service_sid=_setting('TWILIO_MESSAGING_SERVICE_SID'), status_callback=callback), None
        if self.channel == 'whatsapp':
            if not rendered.provider_template_id:
                return None, 'no_template'
            values = [v for _, v in rendered.variables]
            return cfg.build_whatsapp_request(
                e164, rendered.provider_template_id, values, account_sid=sid, auth_token=token,
                whatsapp_from=_setting('TWILIO_WHATSAPP_FROM'), status_callback=callback), None
        if self.channel == 'voice':
            if not rendered.body:
                return None, 'no_template'
            lang = rendered.language if rendered.language in cfg.VOICES else 'en'
            twiml = cfg.build_voice_twiml(rendered.body, lang, f'{callback}?kind=gather&lang={lang}')
            return cfg.build_voice_request(e164, twiml, account_sid=sid, auth_token=token,
                                           voice_from=_setting('TWILIO_VOICE_FROM'), status_callback=callback), None
        return None, 'bad_channel'

    def send(self, delivery, rendered, contact=''):
        e164 = cfg.to_e164(contact)
        if e164 is None:
            return SendResult(False, error_code='invalid_phone')
        if is_test_mode() and e164.lstrip('+') not in whitelist():
            logger.warning('twilio test mode: %s to %s not sent (not in NOTIFY_TEST_NUMBERS)', self.channel,
                           mask_contact(e164))
            return SendResult(False, error_code='test_mode_blocked', skipped=True)
        if missing_config(self.channel):
            logger.error('twilio %s not configured, missing: %s', self.channel, ','.join(missing_config(self.channel)))
            return SendResult(False, error_code='not_configured')
        request, err = self.build_request(rendered, e164)
        if request is None:
            return SendResult(False, error_code=err)
        parsed = self._execute(request, getattr(delivery, 'id', ''))
        return SendResult(parsed.ok, provider_id=parsed.provider_id, error_code=parsed.error_code,
                          retriable=parsed.retriable)

    def _execute(self, request, delivery_id):
        """HTTP with timeouts; retry only on timeouts / connection errors / 5xx (never on 4xx)."""
        attempts = max(1, int(_setting('TWILIO_HTTP_MAX_ATTEMPTS', 2) or 1))
        timeout = (CONNECT_TIMEOUT, int(_setting('TWILIO_HTTP_TIMEOUT', 15) or 15))
        parsed = cfg.Parsed(False, error_code='http_error')
        for attempt in range(1, attempts + 1):
            try:
                resp = requests.post(request.url, data=request.form, auth=request.auth, timeout=timeout)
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
            logger.warning('twilio %s send failed: http=%s code=%s retriable=%s delivery=%s', self.channel,
                           status_code, parsed.error_code, parsed.retriable, delivery_id)
        return parsed

    # ------------------------------------------------------------------ webhooks

    def verify_webhook(self, request):
        token = _setting('TWILIO_AUTH_TOKEN')
        base = webhook_base()
        if not token or not base:
            return False                       # never open when unconfigured
        url = base + request.get_full_path()   # Twilio signs the exact URL it called, query string included
        return cfg.valid_signature(token, url, cfg.form_params(request.body),
                                   request.headers.get('X-Twilio-Signature', ''))

    def parse_status_webhook(self, request):
        return [StatusUpdate(provider=self.name, provider_id=u['provider_id'], status=u['status'],
                             error_code=u['error_code'], kind=u['kind'], phone=u['phone'], channel=u['channel'],
                             duration_seconds=u['duration_seconds'], digit=u['digit'])
                for u in cfg.parse_webhook(cfg.form_params(request.body))]

    def webhook_reply(self, request):
        """TwiML Twilio must get back for a <Gather> answer (anything else would be read out as an error)."""
        params = cfg.form_params(request.body)
        if request.GET.get('kind') != 'gather' or 'Digits' not in params:
            return None
        return cfg.build_gather_reply(params.get('Digits', ''), request.GET.get('lang', 'en'))
