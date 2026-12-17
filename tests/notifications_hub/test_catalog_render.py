"""Catalog, ladders, guardrails, rendering."""
import pytest

from notifications.hub import catalog, policy, publish
from notifications.hub.catalog import CATALOG, DEFAULT_LADDERS, CALL_TASK
from notifications.hub.render import LIMITS, RenderError, TEXTS, render
from notifications.hub.texts import TEXTS as ALL_TEXTS
from notifications.models import NotificationEvent

EXPECTED = {'fee_due_soon': 2, 'fee_overdue': 2, 'bus_arriving': 3, 'child_absent_no_leave': 5,
            'child_absent_with_leave_info': 2, 'circular_published': 1, 'exam_result_published': 1,
            'fee_receipt': 1, 'pickup_delay': 3, 'emergency_broadcast': 5}


def test_catalog_contains_the_required_events_with_default_severities():
    assert {k: v.default_severity for k, v in CATALOG.items()} == EXPECTED


@pytest.mark.parametrize('key', list(CATALOG))
def test_every_event_has_english_and_hindi_text_for_each_channel(key):
    spec = CATALOG[key]
    for channel in spec.channels:
        group = {'in_app': 'app', 'push': 'app'}.get(channel, channel)
        assert set(ALL_TEXTS[key][group]) >= {'en', 'hi'}, (key, channel)


@pytest.mark.parametrize('key', list(CATALOG))
def test_default_ladders_validate_and_use_only_channels_with_templates(key):
    assert policy.validate_policy(key) == []
    for sev in CATALOG[key].severities():
        for step in catalog.ladder_for(CATALOG[key], sev):
            for ch in step['channels']:
                assert ch == CALL_TASK or ch in CATALOG[key].channels, (key, sev, ch)


def test_default_ladders_match_the_plan():
    assert [s['channels'] for s in DEFAULT_LADDERS[1]] == [['in_app', 'push']]
    assert DEFAULT_LADDERS[2][0]['channels'] == ['in_app', 'push', 'whatsapp'] and DEFAULT_LADDERS[2][1]['channels'] == ['sms']
    assert DEFAULT_LADDERS[3][0]['wait_seconds'] == 120 and DEFAULT_LADDERS[3][1]['channels'] == ['sms']
    assert [s['channels'] for s in DEFAULT_LADDERS[4]] == [['in_app', 'push', 'whatsapp', 'sms'], ['voice'], [CALL_TASK]]
    union5 = {c for s in DEFAULT_LADDERS[5] for c in s['channels']}
    assert {'whatsapp', 'sms', 'push', 'voice', CALL_TASK} <= union5


def test_absent_with_leave_never_calls():
    spec = CATALOG['child_absent_with_leave_info']
    assert 'voice' not in spec.channels
    assert all('voice' not in s['channels'] for s in catalog.ladder_for(spec, 2))


def test_missing_required_payload_and_sensitive_keys_are_rejected(org_a):
    with pytest.raises(ValueError):
        catalog.check_payload(CATALOG['fee_due_soon'], {'amount': '1'})
    with pytest.raises(ValueError):
        catalog.check_payload(CATALOG['exam_result_published'], {'exam_name': 'x', 'marks': 90})
    with pytest.raises(ValueError):
        catalog.check_payload(CATALOG['fee_receipt'], {'amount': 1, 'receipt_no': 'r', 'medical_note': 'x'})
    with pytest.raises(ValueError):
        publish('no_such_event', organization=org_a)


# ------------------------------------------------------------ guardrails

def test_sev5_must_keep_whatsapp_sms_voice_and_call_task():
    full = DEFAULT_LADDERS[5]
    assert policy.validate_policy('child_absent_no_leave', ladder=full) == []
    no_voice = [{'channels': ['whatsapp', 'sms'], 'wait_seconds': 0, 'require_ack': True}, full[2], full[3]]
    assert policy.validate_policy('child_absent_no_leave', ladder=no_voice)
    no_task = [full[0], full[1]]
    assert policy.validate_policy('child_absent_no_leave', ladder=no_task)
    no_sms_first = [{'channels': ['whatsapp', 'voice'], 'wait_seconds': 0, 'require_ack': True}] + full[1:] + \
                   [{'channels': ['sms'], 'wait_seconds': 0, 'require_ack': False}]
    assert policy.validate_policy('child_absent_no_leave', ladder=no_sms_first)


def test_sev5_cannot_be_disabled_or_lowered_or_stripped_of_calls():
    assert policy.validate_policy('child_absent_no_leave', enabled=False)
    assert policy.validate_policy('child_absent_no_leave', calls_allowed=False)
    assert policy.validate_policy('child_absent_no_leave', severity_override=4)
    assert policy.validate_policy('emergency_broadcast', severity_override=3)
    assert policy.validate_policy('fee_due_soon', severity_override=5)       # raising to 5 inherits the guardrails
    assert policy.validate_policy('fee_due_soon', severity_override=4, ladder=None)      # no voice text for it
    assert policy.validate_policy('fee_overdue', severity_override=4) == []
    assert policy.validate_policy('fee_due_soon', enabled=False) == []


@pytest.mark.parametrize('ladder', [
    [], 'x', [{'channels': []}], [{'channels': ['telegram']}], [{'channels': ['sms'], 'wait_seconds': -1}],
    [{'channels': ['sms'], 'wait_seconds': 'x'}], [{'channels': [CALL_TASK]}],
    [{'channels': ['whatsapp', CALL_TASK]}], [{'channels': ['sms'], 'repeat': 9}],
    [{'channels': ['sms'], 'assign_role': 'x', 'wait_seconds': 0}] * 7,
])
def test_malformed_ladders_are_rejected(ladder):
    assert policy.validate_policy('fee_due_soon', ladder=ladder)


def test_channel_without_template_is_rejected():
    assert policy.validate_policy('circular_published', ladder=[{'channels': ['voice'], 'wait_seconds': 0}])


# ------------------------------------------------------------ rendering

def _ev(event_type, **payload):
    return NotificationEvent(event_type=event_type, payload=payload)


def test_render_english_and_hindi_inject_school_and_first_name():
    ev = _ev('fee_due_soon', amount='1,000.00', due_date='2026-12-20')
    en = render(ev, 'whatsapp', 'en', 'Sunrise School', 'Aarav')
    hi = render(ev, 'whatsapp', 'hi', 'Sunrise School', 'Aarav')
    assert 'Sunrise School' in en.body and 'Aarav' in en.body and '20 Dec 2026' in en.body
    assert 'फीस' in hi.body and 'Sunrise School' in hi.body and hi.language == 'hi'


def test_unknown_language_falls_back_to_english():
    out = render(_ev('fee_receipt', amount='5', receipt_no='R1'), 'in_app', 'ta', 'S', 'Kid')
    assert out.language == 'en'


def test_sms_stays_within_160_even_with_long_names():
    ev = _ev('fee_overdue', amount='123456789.00', days_overdue=45)
    for lang in ('en', 'hi'):
        out = render(ev, 'sms', lang, 'The Extraordinarily Long International School Name', 'Maximilian-Alexander')
        assert len(out.body) <= LIMITS['sms']
        assert out.title == ''


def test_variables_are_sanitised():
    ev = _ev('emergency_broadcast', message='<b>Fire</b>\n{{school}} drill\x00 now')
    out = render(ev, 'sms', 'en', 'S', '')
    assert '<' not in out.body and '{{' not in out.body and '\n' not in out.body and '\x00' not in out.body


def test_missing_variable_is_a_render_error():
    with pytest.raises(RenderError):
        render(_ev('fee_due_soon', amount='1'), 'sms', 'en', 'S', 'K')


def test_no_template_for_a_channel_is_a_render_error():
    with pytest.raises(RenderError):
        render(_ev('circular_published', circular_title='x'), 'voice', 'en', 'S', '')


def test_whatsapp_variables_listed_in_order_for_template_parameters():
    out = render(_ev('fee_due_soon', amount='10', due_date='2026-12-20'), 'whatsapp', 'en', 'S', 'Kid')
    assert [n for n, _ in out.variables] == ['school', 'child', 'amount', 'due_date']   # school is always {{1}}
    assert out.template_name == 'kaksha_fee_due_soon_whatsapp_en'


def test_no_sensitive_words_in_any_text():
    banned = ('marks', 'score', 'medical', 'counsel', 'diagnos', 'अंक')
    for key, groups in ALL_TEXTS.items():
        for group, langs in groups.items():
            for lang, (title, body) in langs.items():
                low = (title + body).lower()
                assert not any(b in low for b in banned), (key, group, lang)


def test_ack_link_appended_when_it_fits():
    ev = _ev('child_absent_no_leave', date='2026-12-16')
    wa = render(ev, 'whatsapp', 'en', 'S', 'Kid', ack_url='https://x.example/a/TOKEN')
    assert wa.body.endswith('https://x.example/a/TOKEN')
    voice = render(ev, 'voice', 'en', 'S', 'Kid', ack_url='https://x.example/a/TOKEN')
    assert 'https' not in voice.body


def test_catalog_metadata_carries_real_preview_texts_for_every_event():
    import re
    from notifications.hub.catalog import CATALOG, catalog_metadata
    meta = {m['event_type']: m for m in catalog_metadata()}
    assert set(meta) == set(CATALOG)
    for key, row in meta.items():
        assert set(row['previews']) == {'en', 'hi'}, key
        for lang, text in row['previews'].items():
            assert text.strip() and not re.search(r'{{|}}', text), (key, lang)        # every variable was filled
            assert '…' not in text, (key, lang)                                      # no variable lacked an example
    assert meta['fee_due_soon']['previews']['en'] == (
        "Kaksha Public School: Aarav's fee Rs 4,500 is due on 20 Dec. Please pay on time.")
