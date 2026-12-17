"""
Template rendering: event x channel x language -> Rendered(title, body, ...).

* {{variables}} come from the event payload plus ``school`` and ``child`` (first name only).
* Values are neutralised (control characters, '{{', '}}', '<', '>' removed; whitespace collapsed)
  and capped per variable so an SMS stays inside its limit.
* Language falls back to English when a template is missing in the requested language.
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from .catalog import get_spec
from .texts import TEXTS

LANGUAGES = {'en': 'English', 'hi': 'हिन्दी (Hindi)'}
FALLBACK_LANGUAGE = 'en'
GROUP = {'in_app': 'app', 'push': 'app', 'whatsapp': 'whatsapp', 'sms': 'sms', 'voice': 'voice'}
LIMITS = {'sms': 160, 'whatsapp': 1024, 'voice': 500, 'push': 178, 'in_app': 1000}
VAR_CAPS = {'sms': 24, 'whatsapp': 120, 'voice': 80, 'push': 60, 'in_app': 200}
SPECIAL_CAPS = {'school': {'sms': 22}, 'child': {'sms': 14}, 'message': {'sms': 60, 'push': 90}}
_VAR_RE = re.compile(r'\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}')
_CTRL_RE = re.compile(r'[\x00-\x1f\x7f]')


class RenderError(Exception):
    pass


class TemplateNotApproved(RenderError):
    """The provider has no approved template for this event/channel (in any usable language)."""


@dataclass
class Rendered:
    channel: str
    language: str
    template_key: str
    title: str
    body: str
    variables: list = field(default_factory=list)   # [(name, value)] in order ({{1}}.. of the provider template)
    provider_template_name: str = ''                # from MessageTemplateMap (approved rows only)
    provider_template_id: str = ''
    dlt_template_id: str = ''
    mapped: bool = False                            # rendered through an approved MessageTemplateMap row

    @property
    def template_name(self):
        """Provider-side template name (WhatsApp/DLT), e.g. kaksha_fee_overdue_whatsapp_hi."""
        return self.provider_template_name or f'{self.template_key}_{self.language}'


def language_names():
    return dict(LANGUAGES)


def clean(value):
    s = '' if value is None else str(value)
    s = _CTRL_RE.sub(' ', s).replace('{{', '').replace('}}', '').replace('<', '').replace('>', '')
    return re.sub(r'\s+', ' ', s).strip()


def _format(name, value):
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.strftime('%d %b %Y')
    if isinstance(value, str) and name.endswith('date') and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return date.fromisoformat(value).strftime('%d %b %Y')
    return value


def _cap(name, channel, value):
    cap = SPECIAL_CAPS.get(name, {}).get(channel, VAR_CAPS.get(channel, 100))
    return value if len(value) <= cap else value[:cap - 1].rstrip() + '…'


def pick_text(event_type, channel, language):
    group = GROUP.get(channel)
    by_lang = TEXTS.get(event_type, {}).get(group)
    if not by_lang:
        raise RenderError(f'no {channel} template for {event_type}')
    for lang in (language, FALLBACK_LANGUAGE):
        if lang in by_lang:
            return lang, by_lang[lang]
    raise RenderError(f'no template text for {event_type}/{channel}')


def render(event, channel, language, school_name, child_first_name='', ack_url='', enforce_approval=False):
    """``enforce_approval`` (real providers): whatsapp/sms/voice are rendered through an APPROVED
    MessageTemplateMap row (provider template + ordered variables, voice = TTS script) or refused with
    TemplateNotApproved. Console/mock providers pass False and render straight from texts.py."""
    spec = get_spec(event.event_type)
    if channel not in spec.templates:
        raise RenderError(f'{event.event_type} has no {channel} template')
    mapped = None
    if enforce_approval and channel in ('whatsapp', 'sms', 'voice'):
        from . import templatemap
        mapped, lang = templatemap.resolve(event.event_type, channel, language, FALLBACK_LANGUAGE)
        if mapped is None:
            raise TemplateNotApproved(f'no approved {channel} template for {event.event_type}')
        title, text = pick_text(event.event_type, channel, lang)[1]
        body = templatemap.from_provider_body(mapped.body, list(mapped.variables)) if mapped.body else text
    else:
        lang, (title, body) = pick_text(event.event_type, channel, language)
    values = {k: v for k, v in (event.payload or {}).items() if not isinstance(v, (dict, list))}
    values['school'] = school_name
    values['child'] = child_first_name
    used = []

    def sub(text):
        def repl(m):
            name = m.group(1)
            if name not in values or values[name] in (None, ''):
                raise RenderError(f'missing variable {name}')
            val = _cap(name, channel, clean(_format(name, values[name])))
            if (name, val) not in used:
                used.append((name, val))
            return val
        return _VAR_RE.sub(repl, text)

    title, body = sub(title), sub(body)
    limit = LIMITS.get(channel, 1000)
    if mapped is not None:
        # The provider template is fixed text: nothing may be appended, and every variable is sent in order.
        ordered = []
        for name in mapped.variables:
            raw = values.get(name)
            if raw in (None, ''):
                raise RenderError(f'missing variable {name}')
            ordered.append((name, _cap(name, channel, clean(_format(name, raw)))))
        return Rendered(channel=channel, language=lang, template_key=spec.templates[channel], title=title[:200],
                        body=body, variables=ordered,
                        provider_template_name=mapped.provider_template_name
                        or f'{spec.templates[channel]}_{lang}',
                        provider_template_id=mapped.provider_template_id, dlt_template_id=mapped.dlt_template_id,
                        mapped=True)
    if ack_url and channel in ('whatsapp', 'sms', 'voice'):
        label = {'en': 'Confirm', 'hi': 'पुष्टि'}.get(lang, 'Confirm')
        extra = f' {label}: {ack_url}'
        if channel != 'voice' and len(body) + len(extra) <= limit:
            body += extra
    if len(body) > limit:
        body = body[:limit - 1].rstrip() + '…'
    return Rendered(channel=channel, language=lang, template_key=spec.templates[channel],
                    title=title[:200], body=body, variables=used)
