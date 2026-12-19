"""
Aggregator adapter for WhatsApp, SMS and voice on Twilio (``NOTIFY_PROVIDER=twilio``), using the official ``twilio``
package for the requests, the TwiML and the webhook signature check.

Our own rules sit IN FRONT of the package and do not depend on it (all tested):

* test mode (``NOTIFY_PROVIDER_TEST_MODE``, ON by default): only numbers in ``NOTIFY_TEST_NUMBERS`` are ever
  contacted; every other number is skipped with ``test_mode_blocked`` BEFORE a client is even created;
* WhatsApp sends only approved templates (``MessageTemplateMap.provider_template_id`` holds the Content SID,
  ``HX...``); SMS sends the rendered text, which must equal the DLT-registered template text;
* the auth token, phone numbers, message text and raw provider errors are never logged or stored. The package's
  own HTTP logger prints request bodies at DEBUG level, so it is pinned to WARNING;
* retries only on 5xx / timeouts / connection errors, 4xx never;
* webhooks are accepted only with a valid ``X-Twilio-Signature`` (never open when the token is unset).

The package is imported only when needed, so the API still starts (and every other channel still works) on a server
where it is not installed yet; sending then reports ``sdk_missing`` and the health screen lists it as missing.
"""
import importlib.util
import logging
import time
from decimal import Decimal

import requests
from django.conf import settings

from . import twilio_config as cfg
from .aggregator import _decimal, _setting, is_test_mode, whitelist
from .base import ChannelAdapter, SendResult, StatusUpdate, mask_contact

logger = logging.getLogger('kaksha.notify')

WEBHOOK_PATH = '/notifications/hub/webhooks/twilio/'
_sleep = time.sleep          # patched in tests


def sdk_installed():
    return importlib.util.find_spec('twilio') is not None


def webhook_base():
    """Public origin Twilio calls back on (it signs the exact URL, so this must match what Twilio is given)."""
    return (_setting('TWILIO_WEBHOOK_BASE_URL') or _setting('NOTIFY_ACK_BASE_URL') or '').rstrip('/')


def missing_config(channel):
    """Names of the settings this channel still needs (empty = ready). Names only, never values."""
    need = []
    if not sdk_installed():
        need.append('twilio package (pip install twilio)')
    need += [n for n in ('TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN') if not _setting(n)]
    if channel == 'sms':
        if not (_setting('TWILIO_SMS_FROM') or _setting('TWILIO_MESSAGING_SERVICE_SID')):
            need.append('TWILIO_SMS_FROM')
    elif channel == 'whatsapp':
        if not _setting('TWILIO_WHATSAPP_FROM'):
            need.append('TWILIO_WHATSAPP_FROM')
    elif channel == 'voice':
        if not _setting('TWILIO_VOICE_FROM'):
            need.append('TWILIO_VOICE_FROM')
        if not webhook_base():
            need.append('TWILIO_WEBHOOK_BASE_URL')      # the keypad (<Gather>) answer comes back here
    return need


def make_client():
    """A Twilio client with our timeout and a quiet HTTP logger. Replaced by a fake in tests."""
    from twilio.http.http_client import TwilioHttpClient
    from twilio.rest import Client
    quiet = logging.getLogger('twilio.http_client')
    quiet.setLevel(logging.WARNING)               # at DEBUG the package would print numbers and message text
    http = TwilioHttpClient(timeout=int(_setting('TWILIO_HTTP_TIMEOUT', 15) or 15), logger=quiet)
    return Client(_setting('TWILIO_ACCOUNT_SID'), _setting('TWILIO_AUTH_TOKEN'), http_client=http)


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

    def build_call(self, rendered, e164):
        """-> (kind, kwargs, None) or (None, None, error_code). Pure apart from reading settings."""
        base = webhook_base()
        callback = f'{base}{WEBHOOK_PATH}' if base else ''
        if self.channel == 'sms':
            if not rendered.body:
                return None, None, 'no_template'
            return 'message', cfg.sms_kwargs(
                e164, rendered.body, sms_from=_setting('TWILIO_SMS_FROM'),
                messaging_service_sid=_setting('TWILIO_MESSAGING_SERVICE_SID'), status_callback=callback), None
        if self.channel == 'whatsapp':
            if not rendered.provider_template_id:
                return None, None, 'no_template'
            values = [v for _, v in rendered.variables]
            return 'message', cfg.whatsapp_kwargs(
                e164, rendered.provider_template_id, values, whatsapp_from=_setting('TWILIO_WHATSAPP_FROM'),
                status_callback=callback), None
        if self.channel == 'voice':
            if not rendered.body:
                return None, None, 'no_template'
            lang = rendered.language if rendered.language in cfg.VOICES else 'en'
            twiml = cfg.build_voice_twiml(rendered.body, lang, f'{callback}?kind=gather&lang={lang}')
            return 'call', cfg.voice_kwargs(e164, twiml, voice_from=_setting('TWILIO_VOICE_FROM'),
                                            status_callback=callback), None
        return None, None, 'bad_channel'

    def send(self, delivery, rendered, contact=''):
        e164 = cfg.to_e164(contact)
        if e164 is None:
            return SendResult(False, error_code='invalid_phone')
        if is_test_mode() and e164.lstrip('+') not in whitelist():
            logger.warning('twilio test mode: %s to %s not sent (not in NOTIFY_TEST_NUMBERS)', self.channel,
                           mask_contact(e164))
            return SendResult(False, error_code='test_mode_blocked', skipped=True)
        if not sdk_installed():
            logger.error('twilio package is not installed: run pip install -r requirements.txt')
            return SendResult(False, error_code='sdk_missing')
        missing = missing_config(self.channel)
        if missing:
            logger.error('twilio %s not configured, missing: %s', self.channel, ','.join(missing))
            return SendResult(False, error_code='not_configured')
        kind, kwargs, err = self.build_call(rendered, e164)
        if kind is None:
            return SendResult(False, error_code=err)
        parsed = self._execute(kind, kwargs, getattr(delivery, 'id', ''))
        return SendResult(parsed.ok, provider_id=parsed.provider_id, error_code=parsed.error_code,
                          retriable=parsed.retriable)

    def _execute(self, kind, kwargs, delivery_id):
        """Call the SDK; retry only on timeouts / connection errors / 5xx (never on 4xx). The error text of the
        package is never kept or logged: only our short code."""
        from twilio.base.exceptions import TwilioRestException
        attempts = max(1, int(_setting('TWILIO_HTTP_MAX_ATTEMPTS', 2) or 1))
        parsed = cfg.Parsed(False, error_code='http_error')
        for attempt in range(1, attempts + 1):
            try:
                client = make_client()
                if kind == 'call':
                    made = client.calls.create(**kwargs)
                    parsed = cfg.parse_created(getattr(made, 'sid', ''), getattr(made, 'status', ''))
                else:
                    made = client.messages.create(**kwargs)
                    parsed = cfg.parse_created(getattr(made, 'sid', ''), getattr(made, 'status', ''),
                                               getattr(made, 'error_code', None))
                return self._done(parsed, None, delivery_id)
            except TwilioRestException as exc:
                parsed = cfg.parse_rest_error(exc.status, exc.code)
                if not parsed.retriable or (exc.status or 0) < 500:
                    return self._done(parsed, exc.status, delivery_id)
            except (requests.Timeout, requests.ConnectionError) as exc:
                code = 'timeout' if isinstance(exc, requests.Timeout) else 'connection_error'
                parsed = cfg.Parsed(False, error_code=code, retriable=True)
            except Exception:                       # anything else is ours or the package's bug: never retry blindly
                logger.exception('twilio %s send crashed (delivery %s)', self.channel, delivery_id)
                return cfg.Parsed(False, error_code='http_error', retriable=False)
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
        if not token or not base or not sdk_installed():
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
