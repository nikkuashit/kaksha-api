"""
Everything MSG91-specific lives in THIS module: endpoint URLs, header names, payload shapes, response and
webhook parsing, error-code mapping. Swapping the aggregator means writing another adapter class plus a
sibling of this module; nothing else in the hub knows these shapes.

All functions here are PURE (no network, no settings, no database): the adapter passes configuration in
and gets plain data back, so they are covered by recorded fixtures in tests/notifications_hub/fixtures/.

!! UNVERIFIED AGAINST THE LIVE SERVICE !!  The shapes below were written from MSG91's documented
Flow (SMS, DLT template id), WhatsApp bulk template and Voice APIs, without calling the service.
Run every channel against the MSG91 sandbox with a test number, compare, and adjust ONLY this file
before go-live (see notifications/HUB.md, "Go-live checklist").
"""
import re
from dataclasses import dataclass, field

# ------------------------------------------------------------------ endpoints and headers (verify live)

SMS_FLOW_URL = 'https://control.msg91.com/api/v5/flow/'
WHATSAPP_BULK_URL = 'https://api.msg91.com/api/v5/whatsapp/whatsapp-outbound-message/bulk/'
VOICE_CALL_URL = 'https://control.msg91.com/api/v5/voice/call/'

AUTH_HEADER = 'authkey'                       # request header carrying the account key
CONTENT_TYPE_HEADER = 'content-type'
WEBHOOK_SECRET_HEADER = 'X-Kaksha-Webhook-Secret'   # configure this custom header on the MSG91 webhook
WEBHOOK_SIGNATURE_HEADER = 'X-Msg91-Signature'      # alternative: hex HMAC-SHA256 of the raw body

# Voice TTS language codes per hub language.
VOICE_LANGUAGES = {'en': 'en-IN', 'hi': 'hi-IN'}
STOP_WORDS = {'stop', 'unsubscribe', 'optout', 'opt out', 'रोकें', 'बंद', 'बंद करें'}


@dataclass
class Request:
    """A ready-to-send HTTP request. ``headers`` and ``json`` hold the key and phone numbers, so they are
    hidden from repr() (and therefore from any accidental log line)."""
    method: str
    url: str
    headers: dict = field(repr=False)
    json: dict = field(repr=False)
    channel: str = ''


@dataclass
class Parsed:
    ok: bool
    provider_id: str = ''
    error_code: str = ''
    retriable: bool = False


# ------------------------------------------------------------------ phone numbers


def to_msisdn(contact):
    """'98765 43210' / '+91 9876543210' / '09876543210' -> '919876543210'; None if it is not an Indian mobile."""
    digits = re.sub(r'\D', '', contact or '')
    if len(digits) == 11 and digits.startswith('0'):
        digits = digits[1:]
    if len(digits) == 10:
        digits = '91' + digits
    if len(digits) == 12 and digits.startswith('91') and digits[2] in '6789':
        return digits
    return None


# ------------------------------------------------------------------ request builders


def _headers(auth_key):
    return {AUTH_HEADER: auth_key, CONTENT_TYPE_HEADER: 'application/json', 'accept': 'application/json'}


def build_sms_request(msisdn, template_id, variables, *, auth_key, sender_id):
    """MSG91 Flow API: a DLT-approved template id + VAR1..VARn values. ``variables`` = ordered values."""
    recipient = {'mobiles': msisdn}
    for i, value in enumerate(variables, 1):
        recipient[f'VAR{i}'] = value
    body = {'template_id': template_id, 'sender': sender_id, 'short_url': '0', 'recipients': [recipient]}
    return Request('POST', SMS_FLOW_URL, _headers(auth_key), body, 'sms')


def build_whatsapp_request(msisdn, template_name, language, variables, *, auth_key, integrated_number):
    """MSG91 WhatsApp bulk template message: body_1..body_n are the {{1}}..{{n}} values."""
    components = {f'body_{i}': {'type': 'text', 'value': value} for i, value in enumerate(variables, 1)}
    body = {
        'integrated_number': integrated_number,
        'content_type': 'template',
        'payload': {
            'messaging_product': 'whatsapp',
            'type': 'template',
            'template': {
                'name': template_name,
                'language': {'code': language, 'policy': 'deterministic'},
                'namespace': None,
                'to_and_components': [{'to': [msisdn], 'components': components}],
            },
        },
    }
    return Request('POST', WHATSAPP_BULK_URL, _headers(auth_key), body, 'whatsapp')


def build_voice_request(msisdn, script, language, *, auth_key, caller_id, dlt_entity_id='', dlt_template_id=''):
    """Text-to-speech call with a one-digit keypad prompt (1 = acknowledge, 2 = talk to the school)."""
    body = {
        'caller_id': caller_id,
        'to': [msisdn],
        'language': VOICE_LANGUAGES.get(language, VOICE_LANGUAGES['en']),
        'text': script,
        'dtmf': {'max_digits': 1, 'timeout_seconds': 10},
        'dlt_entity_id': dlt_entity_id,
        'dlt_template_id': dlt_template_id,
    }
    return Request('POST', VOICE_CALL_URL, _headers(auth_key), body, 'voice')


# ------------------------------------------------------------------ send response parsing

# regex (searched in the lower-cased provider message, first match wins) -> (our error code, retriable)
_ERROR_PATTERNS = (
    (r'authenticat|auth ?key|unauthori[sz]ed', ('auth_failed', False)),
    (r'ip (is )?(blocked|not (white)?listed)', ('ip_blocked', False)),
    (r'balance|insufficient|credit', ('no_balance', False)),
    (r'\bn?dnd\b|ndnc|do not disturb', ('dnd_blocked', False)),
    (r'\bdlt\b|sender ?id|header', ('dlt_error', False)),
    (r'template', ('template_error', False)),
    (r'invalid (mobile|number|phone|recipient)|mobile number', ('invalid_phone', False)),
    (r'opt[- ]?in|not opted', ('not_opted_in', False)),
    (r'24 ?-?hour|session|re-?engagement', ('window_closed', False)),
    (r'\brate\b|too many|throttl', ('rate_limited', True)),
    (r'try again|temporar|busy|timeout', ('provider_busy', True)),
)
_ID_KEYS = ('request_id', 'requestId', 'message_uuid', 'uuid', 'call_id', 'callId', 'message_id', 'id')


def _first(d, keys):
    for k in keys:
        v = d.get(k)
        if v not in (None, '', [], {}):
            return v
    return None


def _message_text(body):
    parts = [body.get(k) for k in ('message', 'errors', 'error', 'detail')]
    out = []
    for p in parts:
        if isinstance(p, (list, tuple)):
            out.extend(str(x) for x in p)
        elif isinstance(p, dict):
            out.extend(str(v) for v in p.values())
        elif p:
            out.append(str(p))
    return ' '.join(out).lower()


def map_error(status_code, body):
    """-> (error_code, retriable). Only a short code of ours is ever kept, never the provider text."""
    if status_code in (401, 403):
        return 'auth_failed', False
    if status_code == 429:
        return 'rate_limited', True
    if status_code and status_code >= 500:
        return 'provider_5xx', True
    text = _message_text(body if isinstance(body, dict) else {})
    for pattern, result in _ERROR_PATTERNS:
        if re.search(pattern, text):
            return result
    return 'provider_rejected', False


def parse_send_response(status_code, body):
    """HTTP status + decoded JSON (dict, or anything else when the body was not JSON) -> Parsed."""
    if not isinstance(body, dict):
        if status_code and status_code >= 500:
            return Parsed(False, error_code='provider_5xx', retriable=True)
        return Parsed(False, error_code='bad_response', retriable=False)
    flag = str(body.get('type') or body.get('status') or '').lower()
    if status_code is not None and 200 <= status_code < 300 and flag in ('success', 'ok', 'queued', 'accepted'):
        pid = _first(body, _ID_KEYS)
        if pid is None and flag == 'success' and isinstance(body.get('message'), str):
            pid = body['message']          # MSG91 flow/voice put the request id in "message"
        return Parsed(True, provider_id=str(pid or '')[:120])
    code, retriable = map_error(status_code, body)
    return Parsed(False, error_code=code, retriable=retriable)


# ------------------------------------------------------------------ webhook parsing

_SMS_STATUS = {'1': 'delivered', 'delivered': 'delivered', 'delivrd': 'delivered',
               '2': 'failed', '9': 'failed', '16': 'failed', '17': 'failed', '25': 'failed', 'failed': 'failed',
               'undeliv': 'failed', 'rejectd': 'failed', 'expired': 'failed',
               '0': 'sent', 'sent': 'sent', 'submitted': 'sent', '3': 'sent'}
_SMS_ERRORS = {'9': 'dnd_blocked', '16': 'rejected', '17': 'dlt_error', '25': 'dnd_blocked', 'expired': 'expired'}
_WA_STATUS = {'sent': 'sent', 'delivered': 'delivered', 'read': 'read', 'failed': 'failed', 'undelivered': 'failed'}
_VOICE_STATUS = {'answered': 'delivered', 'completed': 'delivered', 'connected': 'delivered',
                 'initiated': 'sent', 'ringing': 'sent', 'queued': 'sent',
                 'busy': 'failed', 'no-answer': 'failed', 'no_answer': 'failed', 'noanswer': 'failed',
                 'unanswered': 'failed', 'failed': 'failed', 'canceled': 'failed', 'cancelled': 'failed'}
_VOICE_ERRORS = {'busy': 'busy', 'no-answer': 'no_answer', 'no_answer': 'no_answer', 'noanswer': 'no_answer',
                 'unanswered': 'no_answer', 'failed': 'call_failed', 'canceled': 'call_failed',
                 'cancelled': 'call_failed'}


def _items(payload):
    if isinstance(payload, list):
        return [p for p in payload if isinstance(p, dict)]
    if isinstance(payload, dict):
        for key in ('events', 'data', 'reports', 'statuses'):
            if isinstance(payload.get(key), list):
                return [p for p in payload[key] if isinstance(p, dict)]
        return [payload]
    return []


def _channel_of(item):
    hint = str(item.get('channel') or item.get('object') or '').lower()
    if hint in ('sms', 'whatsapp', 'voice'):
        return hint
    if 'report' in item:
        return 'sms'
    if any(k in item for k in ('call_status', 'callStatus', 'dtmf', 'digit', 'duration')):
        return 'voice'
    if 'status' in item or 'direction' in item:
        return 'whatsapp'
    return ''


def _int(value):
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return 0


def _update(channel, provider_id, status='', error_code='', kind='status', phone='', duration=0, digit=''):
    return {'channel': channel, 'provider_id': provider_id, 'status': status, 'error_code': error_code,
            'kind': kind, 'phone': phone, 'duration_seconds': duration, 'digit': digit}


def parse_webhook(payload):
    """Decoded webhook JSON -> list of normalised dicts (see ``_update``). Unknown shapes are ignored.
    Phone numbers are kept ONLY for inbound STOP (needed to find the guardian), never otherwise."""
    out = []
    for item in _items(payload):
        channel = _channel_of(item)
        pid = str(_first(item, _ID_KEYS) or item.get('requestId') or '')[:120]
        if channel == 'sms':
            for rep in item.get('report') or []:
                if not isinstance(rep, dict):
                    continue
                raw = str(rep.get('status', '')).strip().lower()
                desc = str(rep.get('desc', '')).strip().lower()
                status = _SMS_STATUS.get(raw) or _SMS_STATUS.get(desc) or 'sent'
                err = (_SMS_ERRORS.get(raw) or _SMS_ERRORS.get(desc) or 'sms_failed') if status == 'failed' else ''
                out.append(_update('sms', pid, status, err))
        elif channel == 'whatsapp':
            if str(item.get('direction', '')).lower() == 'inbound':
                text = ' '.join(str(item.get('text') or item.get('message') or '').lower().split())
                if text in STOP_WORDS:
                    out.append(_update('whatsapp', '', kind='optout', phone=str(item.get('from') or '')[:20]))
                continue
            status = _WA_STATUS.get(str(item.get('status', '')).strip().lower())
            if not status:
                continue
            err = ''
            if status == 'failed':
                errors = item.get('errors') or []
                code = errors[0].get('code') if errors and isinstance(errors[0], dict) else item.get('error_code')
                err = f'wa_{code}'[:40] if code else 'wa_failed'
            out.append(_update('whatsapp', pid, status, err))
        elif channel == 'voice':
            raw = str(item.get('call_status') or item.get('callStatus') or item.get('status') or '').strip().lower()
            status = _VOICE_STATUS.get(raw, '')
            digit = str(item.get('dtmf') or item.get('digit') or '').strip()[:1]
            duration = _int(item.get('duration') or item.get('duration_seconds'))
            if not (status or digit or duration):
                continue
            err = _VOICE_ERRORS.get(raw, 'call_failed') if status == 'failed' else ''
            out.append(_update('voice', pid, status, err, duration=duration, digit=digit if digit in '0123456789*#' else ''))
    return out
