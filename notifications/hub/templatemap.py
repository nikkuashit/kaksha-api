"""
Provider template map: event x channel x language -> the aggregator/DLT/Meta template that carries it.

* ``sync_from_catalog()`` creates one MessageTemplateMap row per catalog event x channel x language (en, hi)
  for whatsapp, sms and voice, from ``texts.py`` (``manage.py sync_template_map --from-catalog``).
* The provider text uses numbered variables. ``school`` is ALWAYS {{1}} (one Kaksha number serves every school),
  the rest follow in order of first appearance.
* ``resolve()`` is what the renderer asks: the approved row for the language, else the approved English one,
  else nothing (the send is refused, never faked).
"""
import logging
import re

from ..models_hub import MessageTemplateMap
from .catalog import CATALOG
from .texts import TEXTS

logger = logging.getLogger('kaksha.notify')

CHANNELS = ('whatsapp', 'sms', 'voice')
LANGUAGES = ('en', 'hi')
GROUP = {'whatsapp': 'whatsapp', 'sms': 'sms', 'voice': 'voice'}
_VAR_RE = re.compile(r'\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}')
_NUM_RE = re.compile(r'\{\{\s*(\d+)\s*\}\}')

# Example values used in the paperwork document and the samples shown to the provider consoles.
SAMPLES = {
    'school': 'Sunrise Public School', 'child': 'Aarav', 'amount': '4,500.00', 'due_date': '20 Dec 2026',
    'days_overdue': '12', 'stop': 'Gandhi Chowk', 'date': '16 Dec 2026', 'message': 'School is closed today',
    'circular_title': 'Annual day', 'exam_name': 'Half yearly exam', 'receipt_no': 'RCP-2026-000123',
}


def default_provider_name(event_type, channel, language):
    """Same name the renderer always used: kaksha_<event>_<channel>_<lang>."""
    return f'kaksha_{event_type}_{channel}_{language}'


def ordered_variables(text):
    """Variable names in order of first appearance, with 'school' forced to position 1."""
    seen = []
    for name in _VAR_RE.findall(text):
        if name not in seen:
            seen.append(name)
    if 'school' in seen:
        seen.remove('school')
        seen.insert(0, 'school')
    return seen


def to_provider_body(text, variables):
    """'{{school}}: hi {{child}}' + ['school', 'child'] -> '{{1}}: hi {{2}}'."""
    index = {n: i for i, n in enumerate(variables, 1)}
    return _VAR_RE.sub(lambda m: '{{%d}}' % index[m.group(1)], text).strip()


def from_provider_body(body, variables):
    """Inverse of to_provider_body: '{{1}}' -> '{{school}}' (the renderer substitutes real values)."""
    def repl(m):
        n = int(m.group(1))
        if not 1 <= n <= len(variables):
            raise ValueError(f'placeholder {{{{{n}}}}} has no variable')
        return '{{%s}}' % variables[n - 1]
    return _NUM_RE.sub(repl, body)


def catalog_entries():
    """Every (event, channel, language, text) the catalog defines for the external channels."""
    for spec in CATALOG.values():
        for channel in CHANNELS:
            if channel not in spec.templates:
                continue
            by_lang = TEXTS.get(spec.key, {}).get(GROUP[channel], {})
            for lang in LANGUAGES:
                if lang in by_lang:
                    yield spec, channel, lang, by_lang[lang][1]


def row_defaults(spec, channel, language, text):
    variables = ordered_variables(text)
    return {
        'variables': variables, 'body': to_provider_body(text, variables), 'category': 'utility',
        'provider_template_name': default_provider_name(spec.key, channel, language),
    }


def sync_from_catalog(reset_text=False):
    """Create the missing rows (and, with ``reset_text``, rewrite variables/body of DRAFT rows from texts.py).
    Approved/submitted rows are never touched. -> {'created': n, 'updated': n, 'unchanged': n}"""
    out = {'created': 0, 'updated': 0, 'unchanged': 0}
    for spec, channel, lang, text in catalog_entries():
        defaults = row_defaults(spec, channel, lang, text)
        row, created = MessageTemplateMap.objects.get_or_create(
            event_type=spec.key, channel=channel, language=lang, defaults=defaults)
        if created:
            out['created'] += 1
        elif reset_text and row.approval_status == 'draft' and (
                row.body != defaults['body'] or row.variables != defaults['variables']):
            row.body, row.variables = defaults['body'], defaults['variables']
            row.save(update_fields=['body', 'variables', 'updated_at'])
            out['updated'] += 1
        else:
            out['unchanged'] += 1
    return out


def usable(row):
    """An approved row that has what the aggregator needs to send it."""
    if row is None or row.approval_status != 'approved':
        return False
    if row.channel == 'sms':
        return bool(row.provider_template_id)
    if row.channel == 'whatsapp':
        return bool(row.provider_template_name or row.provider_template_id)
    return True


def resolve(event_type, channel, language, fallback='en'):
    """-> (row, language_used) or (None, None). The requested language if approved, else the fallback."""
    rows = {r.language: r for r in MessageTemplateMap.objects.filter(
        event_type=event_type, channel=channel, language__in={language, fallback})}
    for lang in (language, fallback):
        row = rows.get(lang)
        if usable(row):
            if lang != language:
                logger.warning('hub: %s/%s has no approved %s template; using %s', event_type, channel, language, lang)
            return row, lang
        if row is not None and row.approval_status == 'approved':
            logger.warning('hub: %s/%s/%s is approved but incomplete (missing provider ids)', event_type, channel, lang)
    logger.warning('hub: no approved template for %s/%s (%s, %s): not sending', event_type, channel, language, fallback)
    return None, None


def approval_summary():
    """{'total': n, 'by_status': {...}, 'by_channel': {channel: {status: n}}, 'incomplete_approved': n}"""
    from django.db.models import Count
    rows = MessageTemplateMap.objects.values('channel', 'approval_status').annotate(n=Count('id'))
    by_status, by_channel = {s: 0 for s, _ in MessageTemplateMap.STATUS_CHOICES}, {}
    for r in rows:
        by_status[r['approval_status']] += r['n']
        by_channel.setdefault(r['channel'], {s: 0 for s, _ in MessageTemplateMap.STATUS_CHOICES})[
            r['approval_status']] += r['n']
    incomplete = sum(1 for r in MessageTemplateMap.objects.filter(approval_status='approved')
                     if not usable(r))
    return {'total': sum(by_status.values()), 'by_status': by_status, 'by_channel': by_channel,
            'incomplete_approved': incomplete}
