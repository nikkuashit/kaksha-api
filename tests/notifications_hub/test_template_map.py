"""MessageTemplateMap: sync from the catalog, template hygiene, resolve/fallback, the paperwork document."""
import re
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command

from notifications.hub import paperwork, templatemap
from notifications.hub.catalog import CATALOG
from notifications.hub.render import render, TemplateNotApproved
from notifications.hub.texts import TEXTS
from notifications.models import MessageTemplateMap
from tests.notifications_hub.msg91_helpers import approve_templates

pytestmark = pytest.mark.django_db
BANNED = ('marks', 'score', 'grade', 'medical', 'counsel', 'diagnos', 'password', 'otp', 'http', 'balance', 'अंक')


def expected_rows():
    return {(s.key, c, l) for s in CATALOG.values() for c in ('whatsapp', 'sms', 'voice') if c in s.templates
            for l in ('en', 'hi') if l in TEXTS.get(s.key, {}).get(c, {})}


def test_sync_creates_one_draft_row_per_event_channel_language_and_is_idempotent():
    out = StringIO()
    call_command('sync_template_map', '--from-catalog', stdout=out)
    rows = MessageTemplateMap.objects.all()
    assert {(r.event_type, r.channel, r.language) for r in rows} == expected_rows() and rows.count() >= 30
    assert {r.approval_status for r in rows} == {'draft'} and {r.category for r in rows} == {'utility'}
    assert f'{rows.count()} created' in out.getvalue()
    call_command('sync_template_map', '--from-catalog', stdout=out)
    assert MessageTemplateMap.objects.count() == rows.count() and '0 created' in out.getvalue()


def test_sync_never_touches_approved_rows_and_reset_text_only_refreshes_drafts():
    templatemap.sync_from_catalog()
    a = MessageTemplateMap.objects.get(event_type='fee_due_soon', channel='sms', language='en')
    b = MessageTemplateMap.objects.get(event_type='fee_due_soon', channel='sms', language='hi')
    a.approval_status, a.body = 'approved', 'LIVE TEXT {{1}}'
    a.save()
    b.body = 'edited'
    b.save()
    r = templatemap.sync_from_catalog(reset_text=True)
    a.refresh_from_db(), b.refresh_from_db()
    assert a.body == 'LIVE TEXT {{1}}' and b.body != 'edited' and r['updated'] == 1


def test_school_is_variable_one_and_numbering_is_consistent_everywhere():
    templatemap.sync_from_catalog()
    for r in MessageTemplateMap.objects.all():
        assert r.variables[0] == 'school', r
        nums = [int(n) for n in re.findall(r'\{\{(\d+)\}\}', r.body)]
        assert nums and set(nums) == set(range(1, len(r.variables) + 1)), r
        assert '{{school}}' not in r.body and r.provider_template_name == \
            f'kaksha_{r.event_type}_{r.channel}_{r.language}'
        assert r.body == r.body.strip()


def test_whatsapp_templates_neither_start_nor_end_with_a_variable_and_stay_in_limits():
    templatemap.sync_from_catalog()
    for r in MessageTemplateMap.objects.filter(channel='whatsapp'):
        assert not re.match(r'\{\{\d+\}\}', r.body) and not re.search(r'\{\{\d+\}\}$', r.body), r
        assert len(r.body) <= 1024
    for r in MessageTemplateMap.objects.filter(channel='sms'):
        assert len(paperwork._fill(r.body, r.variables)) <= 160 or r.language == 'hi', r


def test_templates_are_free_of_sensitive_data_and_links():
    templatemap.sync_from_catalog()
    for r in MessageTemplateMap.objects.all():
        low = r.body.lower()
        assert not any(w in low for w in BANNED), (r, low)
        assert not set(r.variables) & {'marks', 'score', 'grade', 'remarks', 'otp', 'password'}


def test_provider_body_round_trip():
    names = ['school', 'child', 'amount']
    text = '{{school}}: pay {{amount}} for {{child}} {{amount}}'
    body = templatemap.to_provider_body(text, names)
    assert body == '{{1}}: pay {{3}} for {{2}} {{3}}'
    assert templatemap.from_provider_body(body, names) == text
    with pytest.raises(ValueError):
        templatemap.from_provider_body('{{9}}', names)
    assert templatemap.ordered_variables('hi {{child}} {{amount}} {{school}}') == ['school', 'child', 'amount']


def test_resolve_prefers_language_then_english_then_nothing():
    approve_templates(channels=('whatsapp',), languages=('en',))
    row, lang = templatemap.resolve('fee_due_soon', 'whatsapp', 'hi')
    assert lang == 'en' and row.language == 'en'
    MessageTemplateMap.objects.filter(language='hi', channel='whatsapp').update(approval_status='approved')
    assert templatemap.resolve('fee_due_soon', 'whatsapp', 'hi')[1] == 'hi'
    MessageTemplateMap.objects.update(approval_status='rejected')
    assert templatemap.resolve('fee_due_soon', 'whatsapp', 'hi') == (None, None)


def ev(event_type, **payload):
    from types import SimpleNamespace
    return SimpleNamespace(event_type=event_type, payload=payload)


def test_render_through_the_map_uses_the_row_text_and_never_appends_links():
    approve_templates(channels=('whatsapp',), languages=('en',))
    MessageTemplateMap.objects.filter(event_type='bus_arriving', channel='whatsapp', language='en').update(
        body='Bus at {{3}} for {{2}} from {{1}}.', variables=['school', 'child', 'stop'])
    out = render(ev('bus_arriving', stop='Gandhi Chowk'), 'whatsapp', 'en', 'Sunrise', 'Aarav',
                 ack_url='https://x.example/ack/T', enforce_approval=True)
    assert out.body == 'Bus at Gandhi Chowk for Aarav from Sunrise.' and out.mapped
    assert out.variables == [('school', 'Sunrise'), ('child', 'Aarav'), ('stop', 'Gandhi Chowk')]
    assert out.template_name == 'kaksha_bus_arriving_whatsapp_en' and 'https' not in out.body


def test_render_enforced_without_approval_raises_but_unenforced_works():
    ev1 = ev('bus_arriving', stop='X')
    with pytest.raises(TemplateNotApproved):
        render(ev1, 'whatsapp', 'en', 'S', 'K', enforce_approval=True)
    assert render(ev1, 'whatsapp', 'en', 'S', 'K').body
    approve_templates(channels=('whatsapp',), languages=('en',))
    assert render(ev1, 'push', 'en', 'S', 'K', enforce_approval=True).body        # app channels are never gated


def test_render_sanitises_values_in_mapped_mode():
    approve_templates(channels=('sms',), languages=('en',))
    out = render(ev('bus_arriving', stop='A{{1}}<b>\n' + 'x' * 100), 'sms', 'en', 'S', 'K', enforce_approval=True)
    stop = dict(out.variables)['stop']
    assert '{{' not in stop and '<' not in stop and '\n' not in stop and len(stop) <= 24


def test_approval_summary_counts():
    approve_templates(channels=('sms',), languages=('en',))
    s = templatemap.approval_summary()
    assert s['by_status']['approved'] == s['by_channel']['sms']['approved'] > 0
    assert s['by_status']['draft'] > 0 and s['total'] == sum(s['by_status'].values())
    assert s['incomplete_approved'] == 0


def test_paperwork_document_covers_every_template_and_checklist():
    md = paperwork.build_markdown()
    for key, channel, lang in expected_rows():
        assert f'`kaksha_{key}_{channel}_{lang}`' in md
    for must in ('DLT', 'Meta Business verification', "Display name: `Kaksha`", 'caller ID', 'STOP',
                 'Opt-in wording', 'Sample consent text', 'रोकें', '{#var#}', 'webhooks/msg91'):
        assert must in md
    assert 'Sunrise Public School' in md


def test_committed_document_is_current_when_present():
    doc = Path(__file__).resolve().parents[3] / 'docs' / 'NOTIFICATION_TEMPLATES.md'
    if not doc.exists():
        pytest.skip('docs/ is outside this repository checkout')
    assert doc.read_text(encoding='utf-8') == paperwork.build_markdown(), \
        'regenerate: manage.py export_template_doc --out ../docs/NOTIFICATION_TEMPLATES.md'
