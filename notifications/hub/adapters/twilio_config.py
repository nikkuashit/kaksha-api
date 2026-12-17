"""
Everything Twilio-specific lives in THIS module: endpoint URLs, form field names, TwiML, response and
webhook parsing, signature maths, error-code mapping. All functions are PURE (no network, no settings, no
database); ``twilio.py`` passes configuration in and gets plain data back, so they are covered by recorded
fixtures in tests/notifications_hub/fixtures/twilio_*.json.

!! UNVERIFIED AGAINST THE LIVE SERVICE !!  Written from Twilio's documented Messages API (SMS and WhatsApp,
Content templates), Calls API with inline TwiML and <Gather>, status callbacks and X-Twilio-Signature.
Run every channel against a Twilio trial/sandbox with a verified test number and adjust ONLY this file
before go-live (see notifications/HUB.md, "Twilio go-live checklist").

Differences from MSG91 worth knowing:
* requests are form-encoded with HTTP Basic auth (Account SID : Auth Token), not JSON with a key header;
* WhatsApp templates are Content templates (``HX...`` ContentSid) with numbered variables as a JSON string;
* SMS to India goes out as plain text, so the DLT-registered text must be matched by the rendered body;
* voice keypad digits arrive on the <Gather> action URL, not on the status callback.
"""
import base64
import hashlib
import hmac
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl
from xml.sax.saxutils import escape

API_ROOT = 'https://api.twilio.com/2010-04-01/Accounts'
STOP_WORDS = {'stop', 'stopall', 'unsubscribe', 'cancel', 'end', 'quit', 'optout', 'opt out', 'रोकें', 'बंद', 'बंद करें'}

# Voice (text-to-speech) per hub language.
VOICES = {'en': ('Google.en-IN-Standard-A', 'en-IN'), 'hi': ('Google.hi-IN-Standard-A', 'hi-IN')}


@dataclass
class Request:
    """A ready-to-send HTTP request. ``form`` holds phone numbers and ``auth`` the secret, so both are hidden
    from repr() (and therefore from any accidental log line)."""
    method: str
    url: str
    form: dict = field(repr=False)
    auth: tuple = field(repr=False)
    channel: str = ''


@dataclass
class Parsed:
    ok: bool
    provider_id: str = ''
    error_code: str = ''
    retriable: bool = False


def messages_url(sid):
    return f'{API_ROOT}/{sid}/Messages.json'


def calls_url(sid):
    return f'{API_ROOT}/{sid}/Calls.json'


# ------------------------------------------------------------------ phone numbers


def to_e164(contact):
    """'98765 43210' / '+91 9876543210' / '09876543210' -> '+919876543210'; None if it is not an Indian mobile."""
    digits = re.sub(r'\D', '', contact or '')
    if len(digits) == 11 and digits.startswith('0'):
        digits = digits[1:]
    if len(digits) == 10:
        digits = '91' + digits
    if len(digits) == 12 and digits.startswith('91') and digits[2] in '6789':
        return '+' + digits
    return None


def _e164(number):
    """A configured sender: '+14155238886', 'whatsapp:+14155238886' or '14155238886' -> '+14155238886'."""
    digits = re.sub(r'\D', '', str(number or '').replace('whatsapp:', ''))
    return '+' + digits if digits else ''


# ------------------------------------------------------------------ request builders


def _sender(form, sms_from='', messaging_service_sid=''):
    if messaging_service_sid:
        form['MessagingServiceSid'] = messaging_service_sid
    else:
        form['From'] = _e164(sms_from)


def build_sms_request(e164, body, *, account_sid, auth_token, sms_from='', messaging_service_sid='',
                      status_callback=''):
    form = {'To': e164, 'Body': body}
    _sender(form, sms_from, messaging_service_sid)
    if status_callback:
        form['StatusCallback'] = status_callback
    return Request('POST', messages_url(account_sid), form, (account_sid, auth_token), 'sms')


def build_whatsapp_request(e164, content_sid, variables, *, account_sid, auth_token, whatsapp_from,
                           status_callback=''):
    """WhatsApp template message: ContentSid plus ContentVariables '{"1": "...", "2": "..."}'."""
    import json
    form = {
        'To': f'whatsapp:{e164}',
        'From': f'whatsapp:{_e164(whatsapp_from)}',
        'ContentSid': content_sid,
        'ContentVariables': json.dumps({str(i): str(v) for i, v in enumerate(variables, 1)}, ensure_ascii=False),
    }
    if status_callback:
        form['StatusCallback'] = status_callback
    return Request('POST', messages_url(account_sid), form, (account_sid, auth_token), 'whatsapp')


def build_voice_twiml(script, language, gather_url):
    """Say the message, then listen for one keypad digit (1 = acknowledge, 2 = talk to the school)."""
    voice, lang = VOICES.get(language, VOICES['en'])
    return (
        '<Response>'
        f'<Gather numDigits="1" timeout="10" method="POST" action="{escape(gather_url, {chr(34): "&quot;"})}">'
        f'<Say voice="{voice}" language="{lang}">{escape(script)}</Say>'
        '</Gather>'
        f'<Say voice="{voice}" language="{lang}">{escape(GOODBYE[language if language in GOODBYE else "en"])}</Say>'
        '</Response>'
    )


GOODBYE = {'en': 'We did not receive a key press. Goodbye.', 'hi': 'कोई विकल्प नहीं चुना गया। धन्यवाद।'}
THANKS = {'en': 'Thank you.', 'hi': 'धन्यवाद।'}


def build_gather_reply(digit, language='en'):
    """TwiML answer to the <Gather> action request (Twilio plays it, then the call ends)."""
    voice, lang = VOICES.get(language, VOICES['en'])
    said = THANKS.get(language, THANKS['en'])
    return (f'<?xml version="1.0" encoding="UTF-8"?><Response><Say voice="{voice}" language="{lang}">'
            f'{escape(said)}</Say><Hangup/></Response>')


def build_voice_request(e164, twiml, *, account_sid, auth_token, voice_from, status_callback=''):
    form = {'To': e164, 'From': _e164(voice_from), 'Twiml': twiml}
    if status_callback:
        form['StatusCallback'] = status_callback
        form['StatusCallbackMethod'] = 'POST'
        form['StatusCallbackEvent'] = 'initiated ringing answered completed'
    return Request('POST', calls_url(account_sid), form, (account_sid, auth_token), 'voice')


# ------------------------------------------------------------------ error mapping

# Twilio error code -> (our error code, retriable). Only a short code of ours is ever kept.
_CODES = {
    20003: ('auth_failed', False), 20404: ('provider_rejected', False),
    20429: ('rate_limited', True), 63018: ('rate_limited', True),
    21211: ('invalid_phone', False), 21214: ('invalid_phone', False), 21217: ('invalid_phone', False),
    21614: ('invalid_phone', False), 63024: ('invalid_phone', False), 30006: ('invalid_phone', False),
    21408: ('geo_blocked', False), 21215: ('geo_blocked', False),
    21608: ('trial_unverified', False), 21610: ('not_opted_in', False), 63015: ('not_opted_in', False),
    21606: ('sender_error', False), 21212: ('sender_error', False), 21612: ('sender_error', False),
    63007: ('sender_error', False), 63112: ('sender_error', False),
    63016: ('window_closed', False), 63051: ('window_closed', False),
    63049: ('template_error', False), 63021: ('template_error', False), 21656: ('template_error', False),
    63005: ('template_error', False), 63003: ('template_error', False), 63013: ('template_error', False),
    30007: ('dlt_error', False), 30004: ('blocked', False), 30003: ('unreachable', False),
    30005: ('invalid_phone', False), 30008: ('sms_failed', False), 30001: ('provider_busy', True),
    13224: ('invalid_phone', False), 13225: ('geo_blocked', False), 13227: ('geo_blocked', False),
    20500: ('provider_5xx', True),
}


def map_error(status_code, body):
    """-> (error_code, retriable) from an error response."""
    if status_code in (401, 403):
        return 'auth_failed', False
    code = body.get('code') if isinstance(body, dict) else None
    try:
        code = int(code)
    except (TypeError, ValueError):
        code = None
    if code in _CODES:
        return _CODES[code]
    if status_code == 429:
        return 'rate_limited', True
    if status_code and status_code >= 500:
        return 'provider_5xx', True
    return 'provider_rejected', False


def parse_send_response(status_code, body):
    """HTTP status + decoded JSON -> Parsed. Twilio answers 201 with {"sid": ..., "status": "queued"}."""
    if not isinstance(body, dict):
        if status_code and status_code >= 500:
            return Parsed(False, error_code='provider_5xx', retriable=True)
        return Parsed(False, error_code='bad_response', retriable=False)
    sid = str(body.get('sid') or '')
    if status_code is not None and 200 <= status_code < 300 and sid:
        if str(body.get('status', '')).lower() in ('failed', 'undelivered'):
            return Parsed(False, error_code=map_error(None, {'code': body.get('error_code')})[0], retriable=False)
        return Parsed(True, provider_id=sid[:120])
    code, retriable = map_error(status_code, body)
    return Parsed(False, error_code=code, retriable=retriable)


# ------------------------------------------------------------------ webhooks

_MESSAGE_STATUS = {'accepted': 'sent', 'scheduled': 'sent', 'queued': 'sent', 'sending': 'sent', 'sent': 'sent',
                   'delivered': 'delivered', 'read': 'read', 'undelivered': 'failed', 'failed': 'failed'}
_CALL_STATUS = {'queued': 'sent', 'initiated': 'sent', 'ringing': 'sent', 'in-progress': 'delivered',
                'completed': 'delivered', 'busy': 'failed', 'no-answer': 'failed', 'failed': 'failed',
                'canceled': 'failed'}
_CALL_ERRORS = {'busy': 'busy', 'no-answer': 'no_answer', 'failed': 'call_failed', 'canceled': 'call_failed'}


def form_params(body):
    """Raw webhook body -> {name: value} (last value wins; Twilio never repeats a name for these events)."""
    try:
        text = body.decode('utf-8') if isinstance(body, (bytes, bytearray)) else str(body or '')
    except UnicodeDecodeError:
        return {}
    return dict(parse_qsl(text, keep_blank_values=True))


def signature(auth_token, url, params):
    """X-Twilio-Signature: base64(HMAC-SHA1(token, url + name+value of every param sorted by name))."""
    data = url + ''.join(f'{k}{params[k]}' for k in sorted(params))
    digest = hmac.new(auth_token.encode(), data.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def valid_signature(auth_token, url, params, header):
    if not (auth_token and header):
        return False
    return hmac.compare_digest(signature(auth_token, url, params).encode(), header.strip().encode())


def _int(value):
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return 0


def _update(channel, provider_id, status='', error_code='', kind='status', phone='', duration=0, digit=''):
    return {'channel': channel, 'provider_id': provider_id, 'status': status, 'error_code': error_code,
            'kind': kind, 'phone': phone, 'duration_seconds': duration, 'digit': digit}


def parse_webhook(params):
    """Form params -> list of normalised dicts (see ``_update``). Phone numbers are kept ONLY for inbound
    STOP (needed to find the guardian), never otherwise."""
    out = []
    if params.get('CallSid'):
        pid = params['CallSid'][:120]
        raw = params.get('CallStatus', '').strip().lower()
        status = _CALL_STATUS.get(raw, '')
        digit = params.get('Digits', '').strip()[:1]
        digit = digit if digit in '0123456789*#' else ''
        duration = _int(params.get('CallDuration'))
        if status or digit or duration:
            err = _CALL_ERRORS.get(raw, 'call_failed') if status == 'failed' else ''
            out.append(_update('voice', pid, status, err, duration=duration, digit=digit))
        return out
    pid = (params.get('MessageSid') or params.get('SmsSid') or '')[:120]
    channel = 'whatsapp' if params.get('From', '').startswith('whatsapp:') or \
        params.get('To', '').startswith('whatsapp:') else 'sms'
    status_raw = (params.get('MessageStatus') or '').strip().lower()
    if not status_raw and params.get('Body') is not None:       # inbound message from a guardian
        text = ' '.join(params['Body'].lower().split())
        if text in STOP_WORDS:
            phone = re.sub(r'\D', '', params.get('From', ''))[:20]
            out.append(_update(channel, '', kind='optout', phone=phone))
        return out
    status = _MESSAGE_STATUS.get(status_raw)
    if not status:
        return out
    err = ''
    if status == 'failed':
        code = params.get('ErrorCode', '')
        if channel == 'whatsapp':
            err = f'wa_{code}'[:40] if code else 'wa_failed'
        else:
            mapped = map_error(None, {'code': code})[0] if code else ''
            err = mapped if mapped != 'provider_rejected' and mapped else 'sms_failed'
    out.append(_update(channel, pid, status, err))
    return out
