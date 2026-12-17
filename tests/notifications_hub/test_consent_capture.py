"""Consent captured where guardians are created: admission form, student import, onboarding sheets."""
import pytest

from academics import student_import as si
from academics.models import Parent
from notifications.hub import clock
from notifications.hub.consent import capture_consent, parse_yes_no
from notifications.hub import recipients as rec_mod
from notifications.models import ChannelConsent, HubSettings
from tenants.models import AuditLog
from tests.bugfix.acad_people_helpers import make_parent, make_section, make_year
from tests.onboarding.test_students_parents import (  # noqa: F401  (helpers and fixtures reused)
    _fast_hasher, admin, commit, prow, section, sheets, srow, upload,
)

pytestmark = pytest.mark.django_db
ADMISSIONS = '/academics/admissions/'


def consent(parent, channel):
    row = ChannelConsent.all_objects.filter(guardian=parent, channel=channel).first()
    return (row.status, row.source) if row else None


def admission_body(section, **parent_kw):
    parent = dict(first_name='Pa', last_name='Rent', relation='father', phone='9111111111', email='pa@x.com')
    parent.update(parent_kw)
    return dict(first_name='Adm', last_name='Kid', date_of_birth='2015-03-03', gender='male',
                current_section=str(section.id), parents=[parent])


# ------------------------------------------------------------------ unit

def test_parse_yes_no():
    assert [parse_yes_no(v) for v in ('Yes', ' y ', 'TRUE', '1', 'हाँ')] == [True] * 5
    assert [parse_yes_no(v) for v in ('No', 'n', 'false', '0', 'नहीं')] == [False] * 5
    assert parse_yes_no('') is None and parse_yes_no(None) is None and parse_yes_no(True) is True
    with pytest.raises(ValueError):
        parse_yes_no('maybe')


def test_capture_writes_only_what_was_answered(org_a):
    p = make_parent(org_a)
    assert capture_consent(p, whatsapp=None, sms=None) == []
    assert not ChannelConsent.all_objects.exists()                       # default unchanged when absent
    assert capture_consent(p, whatsapp=True, sms=False, source='admission', now=clock.now()) == [
        ('whatsapp', 'opted_in'), ('sms', 'opted_out')]
    assert consent(p, 'whatsapp') == ('opted_in', 'admission') and consent(p, 'sms') == ('opted_out', 'admission')
    assert consent(p, 'voice') is None
    row = ChannelConsent.all_objects.get(guardian=p, channel='whatsapp')
    assert row.opted_in_at and row.organization_id == org_a.id


def test_capture_is_idempotent_and_audited_without_phone_numbers(org_a):
    p = make_parent(org_a, phone='9876512345')
    capture_consent(p, whatsapp=True, source='import')
    assert capture_consent(p, whatsapp=True, source='import') == []
    rows = AuditLog.objects.filter(action='notify_consent')
    assert rows.count() == 1
    assert '9876512345' not in str(rows[0].changes) and rows[0].changes['extra']['channel'] == 'whatsapp'


def test_a_stop_reply_is_never_reversed_by_a_form_or_import(org_a):
    p = make_parent(org_a)
    rec_mod.set_consent(p, 'whatsapp', 'opted_out', 'whatsapp_stop', clock.now())
    assert capture_consent(p, whatsapp=True, source='admission') == []
    assert consent(p, 'whatsapp') == ('opted_out', 'whatsapp_stop')
    rec_mod.set_consent(p, 'sms', 'opted_out', 'admin', clock.now())
    assert capture_consent(p, sms=True, source='admission') == [('sms', 'opted_in')]   # an admin's choice may change


def test_consent_drives_the_hub_for_that_guardian(org_a):
    p = make_parent(org_a)
    cfg = HubSettings(organization=org_a, enabled=True, assume_consent_for_transactional=False)
    assert not rec_mod.consent_allows(cfg, p, 'whatsapp')
    capture_consent(p, whatsapp=True, source='admission')
    assert rec_mod.consent_allows(cfg, p, 'whatsapp') and not rec_mod.consent_allows(cfg, p, 'sms')
    capture_consent(p, whatsapp=False, source='admission')
    assert not rec_mod.consent_allows(cfg, p, 'whatsapp')


# ------------------------------------------------------------------ admission form

def test_admission_flags_are_recorded_with_source_admission(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    r = c.post(ADMISSIONS, admission_body(make_section(org_a), whatsapp_opt_in=True, sms_opt_in=False,
                                          voice_opt_in=True), format='json')
    assert r.status_code == 201, r.content
    p = Parent.all_objects.get()
    assert consent(p, 'whatsapp') == ('opted_in', 'admission') and consent(p, 'sms') == ('opted_out', 'admission')
    assert consent(p, 'voice') == ('opted_in', 'admission')


def test_admission_without_flags_changes_nothing(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    assert c.post(ADMISSIONS, admission_body(make_section(org_a)), format='json').status_code == 201
    assert not ChannelConsent.all_objects.exists()
    body = admission_body(make_section(org_a), phone='9222222222', email='b@x.com', whatsapp_opt_in=None)
    body.update(first_name='Other', last_name='Child', date_of_birth='2013-01-01')
    r = c.post(ADMISSIONS, body, format='json')
    assert r.status_code == 201 and not ChannelConsent.all_objects.exists()


def test_admission_flag_applies_to_an_existing_guardian_too(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    assert c.post(ADMISSIONS, admission_body(sec), format='json').status_code == 201
    assert c.post(ADMISSIONS, {**admission_body(sec, whatsapp_opt_in=True), 'first_name': 'Sib'},
                  format='json').status_code == 201
    assert Parent.all_objects.count() == 1
    assert consent(Parent.all_objects.get(), 'whatsapp') == ('opted_in', 'admission')


def test_admission_rejects_a_non_boolean_flag(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    r = c.post(ADMISSIONS, admission_body(make_section(org_a), whatsapp_opt_in='sure'), format='json')
    assert r.status_code == 400


# ------------------------------------------------------------------ student import (classic path)

def test_import_consent_column_is_parsed_and_recorded_as_import(org_a, section):
    raw = dict(zip(si.ALL_COLUMNS, [''] * len(si.ALL_COLUMNS)))
    raw.update(first_name='A', last_name='B', admission_number='X1', date_of_birth='2015-01-01', gender='male',
               grade='5', section='A', father_name='Dad B', parent_phone='9999999999', messaging_consent='Yes')
    results, summary = si.validate_rows(org_a, [(2, raw)])
    assert summary['valid'] == 1 and results[0].parsed['parent']['consent'] is True
    raw['messaging_consent'] = 'perhaps'
    results, _ = si.validate_rows(org_a, [(2, raw)])
    assert results[0].parsed['parent']['consent'] is None
    assert any(w['field'] == 'messaging_consent' for w in results[0].warnings)
    raw['messaging_consent'] = ''
    assert si.validate_rows(org_a, [(2, raw)])[0][0].parsed['parent']['consent'] is None


def test_import_template_lists_the_optional_column():
    assert 'messaging_consent' in si.ALL_COLUMNS and 'messaging_consent' not in si.REQUIRED_COLUMNS
    assert 'consent' in si.ALIASES


# ------------------------------------------------------------------ onboarding sheets

def test_onboarding_students_sheet_records_consent_as_onboarding(admin, org_a, section):
    r = upload(admin, sheets([srow(messaging_consent='Yes'),
                              srow(admission_number='A002', first_name='Bela', father_name='Asha V',
                                   parent_phone='9000000002', parent_email='', messaging_consent='No'),
                              srow(admission_number='A003', first_name='Chi', father_name='Cha V',
                                   parent_phone='9000000003', parent_email='')]))
    assert r.data['totals']['errors'] == 0, r.data['issues']
    commit(admin, r.data['id'])
    yes = Parent.all_objects.get(phone='9876543210')
    no = Parent.all_objects.get(phone='9000000002')
    blank = Parent.all_objects.get(phone='9000000003')
    assert consent(yes, 'whatsapp') == ('opted_in', 'onboarding') and consent(yes, 'sms') == ('opted_in', 'onboarding')
    assert consent(no, 'whatsapp') == ('opted_out', 'onboarding')
    assert consent(blank, 'whatsapp') is None and consent(blank, 'sms') is None       # blank = unchanged


def test_onboarding_parents_sheet_records_and_updates_consent(admin, org_a, section):
    r = upload(admin, sheets([srow()], [prow(messaging_consent='Yes')]))
    assert r.data['totals']['errors'] == 0, r.data['issues']
    commit(admin, r.data['id'])
    mother = Parent.all_objects.get(phone='9123456780')
    assert consent(mother, 'whatsapp') == ('opted_in', 'onboarding') and consent(mother, 'sms')[0] == 'opted_in'
    # re-upload with No: reported as an update and applied
    r2 = upload(admin, sheets(None, [prow(messaging_consent='No')]))
    assert r2.data['datasets']['parents']['update'] == 1
    commit(admin, r2.data['id'])
    assert consent(mother, 'whatsapp')[0] == 'opted_out'
    # unchanged blank column leaves it alone
    r3 = upload(admin, sheets(None, [prow()]))
    assert r3.data['datasets']['parents']['unchanged'] == 1


def test_consent_column_is_optional_in_both_datasets():
    from onboarding import registry
    for key in ('students', 'parents'):
        col = next(c for c in registry.get(key).columns if c.name == 'messaging_consent')
        assert not col.required and col.label == 'Consent for WhatsApp/SMS (Yes/No)'
