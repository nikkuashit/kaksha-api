"""Generates docs/NOTIFICATION_TEMPLATES.md: every external template exactly as it must be pasted into the
MSG91 / Meta / DLT consoles, plus the paperwork checklist. Source of truth: ``texts.py`` via ``templatemap``.

    manage.py export_template_doc --out ../docs/NOTIFICATION_TEMPLATES.md
"""
import math
import re

from . import templatemap
from .catalog import CATALOG

CHANNEL_TITLES = {'whatsapp': 'WhatsApp', 'sms': 'SMS', 'voice': 'Voice (text-to-speech script)'}
LANG_TITLES = {'en': 'English', 'hi': 'Hindi'}
_NUM = re.compile(r'\{\{(\d+)\}\}')

# WhatsApp footer (not part of the body, no variables) that tells parents how to opt out.
FOOTER = {'en': 'Reply STOP to stop these messages', 'hi': 'ये संदेश बंद करने के लिए STOP लिखकर भेजें'}


def _fill(body, variables):
    return _NUM.sub(lambda m: templatemap.SAMPLES.get(variables[int(m.group(1)) - 1], 'x'), body)


def _dlt(body):
    return _NUM.sub('{#var#}', body)


def _segments(text):
    """SMS segments: 160 characters for plain GSM text, 70 for Unicode (Hindi)."""
    if all(ord(c) < 128 for c in text):
        return 1 if len(text) <= 160 else math.ceil(len(text) / 153)
    return 1 if len(text) <= 70 else math.ceil(len(text) / 67)


def entries():
    out = []
    for spec, channel, lang, text in templatemap.catalog_entries():
        d = templatemap.row_defaults(spec, channel, lang, text)
        out.append((spec, channel, lang, d))
    return out


def _entry_md(spec, channel, lang, d):
    body, variables = d['body'], d['variables']
    sample = _fill(body, variables)
    lines = [f"#### {CHANNEL_TITLES[channel]} / {LANG_TITLES[lang]}", '',
             f"* Template name: `{d['provider_template_name']}`",
             f"* Category: {d['category']}   * Language code: `{lang}`   * Variables: {len(variables)}", '']
    shown = _dlt(body) if channel == 'sms' else body
    label = {'whatsapp': 'Body to paste (Meta / MSG91 WhatsApp)',
             'sms': 'DLT content template to register (variables are {#var#}; map them in MSG91 as VAR1..)',
             'voice': 'TTS script to register as the DLT voice template'}[channel]
    lines += [f'{label}:', '', '```', shown, '```', '']
    lines.append('| Variable | Meaning | Sample value |')
    lines.append('|---|---|---|')
    for i, name in enumerate(variables, 1):
        lines.append(f"| {{{{{i}}}}} | {name} | {templatemap.SAMPLES.get(name, 'x')} |")
    lines.append('')
    count = f'{len(body)} characters as registered; {len(sample)} with sample values'
    if channel == 'sms':
        count += f' (about {_segments(sample)} SMS segment(s)' + (
            '; Hindi is Unicode, 70 characters per segment)' if lang == 'hi' else ')')
    if channel == 'whatsapp':
        count += f' (limit 1024). Optional footer: `{FOOTER[lang]}`'
    lines += [f'Length: {count}.', '', f'Sample: {sample}', '']
    return lines


def build_markdown():
    ents = entries()
    n_wa = sum(1 for e in ents if e[1] == 'whatsapp')
    n_sms = sum(1 for e in ents if e[1] == 'sms')
    n_voice = sum(1 for e in ents if e[1] == 'voice')
    md = [
        '# Kaksha notification templates and paperwork pack', '',
        'Generated from `kaksha-api/notifications/hub/texts.py` by `manage.py export_template_doc` '
        '(do not edit by hand; change `texts.py`, then regenerate and re-submit the changed template).', '',
        f'Totals: {n_wa} WhatsApp, {n_sms} SMS and {n_voice} voice templates (English and Hindi). '
        'The same text is created as draft rows by `manage.py sync_template_map --from-catalog`; after the '
        'provider approves one, set its ids and status to approved in the Django admin '
        '(Notifications > Message template maps).', '',
        'Rules every template follows: the school name is variable {{1}} (ONE Kaksha WhatsApp number, one DLT '
        'entity and one voice caller ID serve every school); the child\'s first name only; no marks, grades, '
        'medical, counselling, fee-defaulter lists, passwords, OTPs or links; WhatsApp templates neither start nor '
        'end with a variable (Meta rule), and are category Utility.', '',
        '## 1. Paperwork checklist (start on day 1; approvals take days)', '',
        '### 1.1 TRAI DLT (SMS and voice)', '',
        '- [ ] Register the entity (Kaksha company) on a DLT portal (Jio, Airtel, Vi, BSNL): principal entity ID '
        '(`MSG91_DLT_ENTITY_ID`). Needs company PAN, GST or incorporation proof, authorised signatory letter.',
        '- [ ] Register the header (sender ID, 6 letters, for example KAKSHA), type Service/Transactional '
        '(`MSG91_SENDER_ID`).',
        '- [ ] Register every SMS content template below (one DLT template per row; category Service implicit/'
        'Transactional). Hindi templates must be registered as Unicode. Record each DLT template ID in the map.',
        '- [ ] Register the voice templates (transactional voice) and the voice caller ID / header per the telecom '
        'operator rules; link the entity, header and templates to MSG91 in the MSG91 DLT panel.',
        '- [ ] Link the DLT entity ID and header to the MSG91 account; create the MSG91 flow/template for each '
        'DLT template with variables named VAR1..VARn in the same order as {{1}}..{{n}}.', '',
        '### 1.2 Meta WhatsApp Business', '',
        '- [ ] Meta Business verification for the Kaksha business (legal name, address, website domain, documents).',
        '- [ ] WhatsApp Business Account created through MSG91 (Embedded Signup); register ONE number and keep it '
        'only for Kaksha (`MSG91_WHATSAPP_NUMBER`, digits with country code 91).',
        "- [ ] Display name: `Kaksha` (must match the website and business name; get the display name approved).",
        '- [ ] Submit every WhatsApp template below as Utility, with the sample values from the tables; add the '
        'footer text where shown. Record the template name and id in the map once approved.',
        '- [ ] Payment/billing: a payment method on the WABA (Meta bills conversations through the aggregator).', '',
        '### 1.3 Voice', '',
        '- [ ] Caller ID / virtual number registered for transactional voice (`MSG91_VOICE_CALLER_ID`); calls go out '
        'only inside the school\'s configured school hours on working days.',
        '- [ ] Confirm the DTMF behaviour with MSG91: 1 = acknowledge, 2 = call me back / talk to the school.', '',
        '### 1.4 Webhooks and account', '',
        '- [ ] In MSG91, set the delivery report / webhook URL to `https://<api-host>/notifications/hub/webhooks/msg91/` '
        'for SMS (DLR), WhatsApp and voice, with the custom header `X-Kaksha-Webhook-Secret: <MSG91_WEBHOOK_SECRET>` '
        '(or an HMAC-SHA256 signature in `X-Msg91-Signature`).',
        '- [ ] Whitelist the API server IP in MSG91 if IP security is enabled; set the auth key only in the server '
        'environment.', '',
        '### 1.5 Consent and opt-out wording', '',
        '**Opt-in wording for the admission form** (tick box, not pre-ticked, stored per guardian):', '',
        '> English: "I agree to receive school notices about my child (attendance, fees, bus, results and '
        'emergencies) from {school name} through Kaksha on WhatsApp, SMS and phone calls. I can stop these '
        'at any time by replying STOP."', '',
        '> Hindi: "मैं सहमत हूँ कि {school name} Kaksha के माध्यम से मेरे बच्चे से जुड़ी सूचनाएँ (उपस्थिति, फीस, बस, '
        'परिणाम और आपात स्थिति) WhatsApp, SMS और फ़ोन कॉल पर भेज सकता है। मैं कभी भी STOP लिखकर इन्हें बंद कर सकता/सकती हूँ।"', '',
        '**Sample consent text for the school to print on the form (paper):** "Parent/guardian name ____ Mobile ____ '
        '[ ] Yes, send WhatsApp/SMS notices   [ ] No, do not send. Signature ____ Date ____".', '',
        '**STOP / opt-out replies** (the hub opts the number out of every channel at once):', '',
        '- English: "You will no longer receive messages from Kaksha on this number. To start again, contact your school office."',
        '- Hindi: "अब आपको इस नंबर पर Kaksha के संदेश नहीं मिलेंगे। दोबारा शुरू करने के लिए अपने स्कूल कार्यालय से संपर्क करें।"',
        '- Words understood as STOP: stop, unsubscribe, optout, रोकें, बंद.',
        '- On voice calls the guardian can press 2 to talk to the school; staff then get a call task.', '',
        '### 1.6 Go-live order', '',
        '1. Run `manage.py sync_template_map --from-catalog` (draft rows).',
        '2. Submit templates (sections 2 onwards); set status `submitted`.',
        '3. When approved, fill `provider_template_id` (SMS: MSG91 template id; WhatsApp: name as registered), '
        '`dlt_template_id`, then set `approved`.',
        '4. Keep `NOTIFY_PROVIDER_TEST_MODE=True` and put pilot phones in `NOTIFY_TEST_NUMBERS` until every '
        'channel has been verified in the sandbox; then turn test mode off and enable the hub per school.', '',
        '## 2. Templates by event', '',
    ]
    by_event = {}
    for spec, channel, lang, d in ents:
        by_event.setdefault(spec.key, []).append((channel, lang, d))
    for key, items in by_event.items():
        spec = CATALOG[key]
        md += [f'### {spec.label} (`{key}`)', '',
               f'Severity {spec.default_severity}' + (f' (possible: {", ".join(map(str, spec.severities()))})'
                                                     if len(spec.severities()) > 1 else '') + f'. {spec.description}', '']
        for channel, lang, d in items:
            md += _entry_md(spec, channel, lang, d)
    md += ['## 3. Events with no external template', '',
           'These go only through the in-app inbox and push (no provider template needed): '
           + ', '.join(f'`{k}`' for k, s in CATALOG.items() if not any(c in s.templates for c in templatemap.CHANNELS))
           + '.', '']
    return '\n'.join(md)
