"""
Everything Twilio-specific that the official ``twilio`` package does NOT do for us. The package sends the requests
(see ``twilio_adapter.py``), builds TwiML and checks webhook signatures; this module holds the rest, all PURE
(no network, no settings, no database):

* the Indian number rules (``to_e164``),
* the keyword arguments for ``client.messages.create`` / ``client.calls.create`` (so they are testable on their own),
* our short error codes for Twilio's numeric ones (``map_error``) and how a created message is judged,
* the voice message TwiML (VoiceResponse / Gather) and the reply to a pressed key,
* the reply to an inbound message for the parent assistant (MessagingResponse),
* turning a status callback into our normalised updates (``parse_webhook``).

Differences from MSG91 worth knowing:
* WhatsApp templates are Content templates (``HX...`` ContentSid) with numbered variables as a JSON string;
* SMS to India goes out as plain text, so the DLT-registered text must be matched by the rendered body;
* voice keypad digits arrive on the <Gather> action URL, not on the status callback.
"""
import json
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl

STOP_WORDS = {'stop', 'stopall', 'unsubscribe', 'cancel', 'end', 'quit', 'optout', 'opt out', 'रोकें', 'बंद', 'बंद करें'}

# Voice (text-to-speech) per hub language.
VOICES = {'en': ('Google.en-IN-Standard-A', 'en-IN'), 'hi': ('Google.hi-IN-Standard-A', 'hi-IN')}
GOODBYE = {'en': 'We did not receive a key press. Goodbye.', 'hi': 'कोई विकल्प नहीं चुना गया। धन्यवाद।'}
THANKS = {'en': 'Thank you.', 'hi': 'धन्यवाद।'}
GATHER_TIMEOUT = 10
CALL_EVENTS = ['initiated', 'ringing', 'answered', 'completed']


@dataclass
class Parsed:
    ok: bool
    provider_id: str = ''
    error_code: str = ''
    retriable: bool = False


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


# ------------------------------------------------------------------ arguments for the SDK calls


def sms_kwargs(e164, body, *, sms_from='', messaging_service_sid='', status_callback=''):
    kw = {'to': e164, 'body': body}
    if messaging_service_sid:
        kw['messaging_service_sid'] = messaging_service_sid
    else:
        kw['from_'] = _e164(sms_from)
    if status_callback:
        kw['status_callback'] = status_callback
    return kw


def whatsapp_kwargs(e164, content_sid, variables, *, whatsapp_from, status_callback=''):
    """WhatsApp template message: ContentSid plus ContentVariables '{"1": "...", "2": "..."}' (a JSON STRING)."""
    kw = {
        'to': f'whatsapp:{e164}',
        'from_': f'whatsapp:{_e164(whatsapp_from)}',
        'content_sid': content_sid,
        'content_variables': json.dumps({str(i): str(v) for i, v in enumerate(variables, 1)}, ensure_ascii=False),
    }
    if status_callback:
        kw['status_callback'] = status_callback
    return kw


def voice_kwargs(e164, twiml, *, voice_from, status_callback=''):
    kw = {'to': e164, 'from_': _e164(voice_from), 'twiml': twiml}
    if status_callback:
        kw.update(status_callback=status_callback, status_callback_method='POST', status_callback_event=list(CALL_EVENTS))
    return kw


# ------------------------------------------------------------------ TwiML (the SDK's builders)


def build_voice_twiml(script, language, gather_url):
    """Say the message, then listen for one keypad digit (1 = acknowledge, 2 = talk to the school)."""
    from twilio.twiml.voice_response import Gather, VoiceResponse
    voice, lang = VOICES.get(language, VOICES['en'])
    response = VoiceResponse()
    gather = Gather(num_digits=1, timeout=GATHER_TIMEOUT, method='POST', action=gather_url)
    gather.say(script, voice=voice, language=lang)
    response.append(gather)
    response.say(GOODBYE.get(language, GOODBYE['en']), voice=voice, language=lang)
    return str(response)


def build_gather_reply(digit, language='en'):
    """TwiML answer to the <Gather> action request (Twilio plays it, then the call ends)."""
    from twilio.twiml.voice_response import VoiceResponse
    voice, lang = VOICES.get(language, VOICES['en'])
    response = VoiceResponse()
    response.say(THANKS.get(language, THANKS['en']), voice=voice, language=lang)
    response.hangup()
    return str(response)


def reply_message(text):
    """TwiML that answers an inbound WhatsApp or SMS message with ``text`` (the parent assistant uses this)."""
    from twilio.twiml.messaging_response import MessagingResponse
    response = MessagingResponse()
    response.message(text)
    return str(response)


# ------------------------------------------------------------------ errors and results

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


def map_error(status_code, code):
    """(HTTP status, Twilio numeric error code) -> (our error code, retriable)."""
    if status_code in (401, 403):
        return 'auth_failed', False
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


def parse_rest_error(status_code, code):
    """A refusal raised by the SDK (``TwilioRestException.status`` / ``.code``) -> Parsed."""
    error, retriable = map_error(status_code, code)
    return Parsed(False, error_code=error, retriable=retriable)


def parse_created(sid, status, error_code=None):
    """The message or call the SDK returned -> Parsed. Twilio normally answers 'queued'; 'failed' is refused."""
    if not sid:
        return Parsed(False, error_code='bad_response')
    if str(status or '').lower() in ('failed', 'undelivered'):
        return Parsed(False, error_code=map_error(None, error_code)[0])
    return Parsed(True, provider_id=str(sid)[:120])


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
    """The X-Twilio-Signature Twilio would send for this URL and form (the SDK's own RequestValidator)."""
    from twilio.request_validator import RequestValidator
    return RequestValidator(auth_token).compute_signature(url, params)


def valid_signature(auth_token, url, params, header):
    if not (auth_token and header):
        return False
    from twilio.request_validator import RequestValidator
    return bool(RequestValidator(auth_token).validate(url, params, header.strip()))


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
            mapped = map_error(None, code)[0] if code else ''
            err = mapped if mapped != 'provider_rejected' and mapped else 'sms_failed'
    out.append(_update(channel, pid, status, err))
    return out
