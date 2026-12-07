"""Health record writes, validation, verification, audit, alert summary."""
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

import health.audit as health_audit
from health.models import StudentHealthRecord
from health.services import emergency_card, medical_alert_summary
from .health_helpers import *  # noqa


@pytest.fixture
def audits(monkeypatch):
    calls = []

    def fake(request, org, action, obj, before=None, after=None, extra=None):
        calls.append((action, obj, extra))
    monkeypatch.setattr(health_audit, '_record_audit', fake)
    return calls


@pytest.fixture
def setup(org_a, make_client):
    section = make_section(org_a)
    st = make_student(org_a, section, blood_group='B+')
    return dict(
        st=st, section=section, admin=make_client(org_a, 'school_admin'),
        parent=parent_client(org_a, make_client, st),
        teacher=teacher_client(org_a, make_client, class_teacher_for=section),
    )


def url(st):
    return f'/health/students/{st.id}/record/'


def murl(st):
    return f'/health/my-children/{st.id}/record/'


def test_empty_record_get_does_not_create(setup):
    r = setup['admin'].get(url(setup['st']))
    assert r.status_code == 200 and r.data['has_record'] is False
    assert r.data['blood_group'] == 'B+'
    assert StudentHealthRecord.objects.count() == 0


def test_admin_writes_and_blood_group_not_editable(setup):
    body = {'allergies': [{'name': 'Milk', 'severity': 'moderate'}], 'notes_for_staff': 'n',
            'dietary_notes': 'No dairy'}
    r = setup['admin'].put(url(setup['st']), body, format='json')
    assert r.status_code == 200, r.data
    rec = StudentHealthRecord.objects.get()
    assert rec.organization == setup['st'].organization and rec.notes_for_staff == 'n'
    assert rec.updated_by == setup['admin'].user
    assert setup['admin'].patch(url(setup['st']), {'blood_group': 'A+'}, format='json').status_code == 400


def test_parent_submission_flow(setup, audits):
    st = setup['st']
    body = {'allergies': [{'name': 'Peanuts', 'severity': 'severe', 'reaction': 'Swelling'}],
            'conditions': [{'name': 'Asthma', 'alert': True}],
            'regular_medication': [{'name': 'Inhaler', 'dose': '2 puffs'}],
            'emergency_doctor_name': 'Dr Rao', 'emergency_doctor_phone': '+91 98765-43210',
            'parent_consent_to_treat': True}
    r = setup['parent'].patch(murl(st), body, format='json')
    assert r.status_code == 200, r.data
    rec = StudentHealthRecord.objects.get()
    assert rec.submitted_by_parent and rec.last_parent_update_at and rec.verified_at is None
    assert rec.consent_recorded_on is not None
    assert r.data['needs_verification'] is True
    assert audits[-1][0] == 'update' and audits[-1][2]['by'] == 'parent'
    # health values never go into the audit extra
    assert 'Peanuts' not in str(audits)
    # admin sees the badge, verifies
    assert setup['admin'].get(url(st)).data['needs_verification'] is True
    v = setup['admin'].post(f'/health/students/{st.id}/verify/')
    assert v.status_code == 200 and v.data['verified'] is True
    rec.refresh_from_db()
    assert rec.verified_by == setup['admin'].user and rec.verified_at
    # a later parent edit clears verification
    setup['parent'].patch(murl(st), {'dietary_notes': 'Vegetarian'}, format='json')
    rec.refresh_from_db()
    assert rec.verified_at is None and rec.verified_by is None
    assert setup['parent'].get(murl(st)).data['verified'] is False


def test_verify_roles_and_missing_record(setup):
    st = setup['st']
    assert setup['admin'].post(f'/health/students/{st.id}/verify/').status_code == 404
    full_record(st)
    for who in ('parent', 'teacher'):
        assert setup[who].post(f'/health/students/{st.id}/verify/').status_code == 403
    assert not StudentHealthRecord.objects.get().verified_at


def test_parent_cannot_set_internal_or_verification_fields(setup):
    st = setup['st']
    for field, val in (('notes_for_staff', 'x'), ('verified_at', '2020-01-01T00:00:00Z'),
                       ('verified_by', 1), ('submitted_by_parent', False), ('student', 'x')):
        r = setup['parent'].patch(murl(st), {field: val}, format='json')
        assert r.status_code == 400, field
    assert StudentHealthRecord.objects.count() == 0


def test_parent_cannot_use_admin_url_to_edit_notes(setup):
    r = setup['parent'].patch(url(setup['st']), {'notes_for_staff': 'x'}, format='json')
    assert r.status_code == 400


def test_validation_limits(setup):
    a, st = setup['admin'], setup['st']
    ok = {'name': 'X', 'severity': 'mild'}
    assert a.patch(url(st), {'allergies': [ok] * 20}, format='json').status_code == 200
    assert a.patch(url(st), {'allergies': [ok] * 21}, format='json').status_code == 400
    assert a.patch(url(st), {'conditions': [{'name': 'c'}] * 21}, format='json').status_code == 400
    assert a.patch(url(st), {'regular_medication': [{'name': 'm'}] * 21}, format='json').status_code == 400
    assert a.patch(url(st), {'allergies': [{'name': 'X', 'severity': 'deadly'}]}, format='json').status_code == 400
    assert a.patch(url(st), {'allergies': [{'name': 'x' * 101, 'severity': 'mild'}]}, format='json').status_code == 400
    assert a.patch(url(st), {'allergies': [{'severity': 'mild'}]}, format='json').status_code == 400
    assert a.patch(url(st), {'allergies': 'peanuts'}, format='json').status_code == 400
    assert a.patch(url(st), {'dietary_notes': 'x' * 1001}, format='json').status_code == 400
    for bad in ('abc', '12', '9' * 30, '<script>'):
        assert a.patch(url(st), {'emergency_doctor_phone': bad}, format='json').status_code == 400, bad
    assert a.patch(url(st), {'emergency_doctor_phone': '+91 98765-43210'}, format='json').status_code == 200


def test_html_is_stripped(setup):
    r = setup['admin'].patch(url(setup['st']), {
        'dietary_notes': 'No <script>alert(1)</script>nuts',
        'allergies': [{'name': '<b>Egg</b>', 'severity': 'mild', 'note': '<img src=x onerror=1>hi'}],
    }, format='json')
    assert r.status_code == 200
    rec = StudentHealthRecord.objects.get()
    assert '<' not in rec.dietary_notes and '<' not in str(rec.allergies)
    assert rec.allergies[0]['name'] == 'Egg'


def test_consent_withdrawn_clears_date(setup):
    p = setup['parent']
    p.patch(murl(setup['st']), {'parent_consent_to_treat': True}, format='json')
    assert StudentHealthRecord.objects.get().consent_recorded_on
    p.patch(murl(setup['st']), {'parent_consent_to_treat': False}, format='json')
    assert StudentHealthRecord.objects.get().consent_recorded_on is None


# ---- audit ---------------------------------------------------------------

def test_audit_view_health_and_update(setup, audits):
    st = setup['st']
    full_record(st)
    setup['admin'].get(url(st))
    assert audits[-1][0] == 'view_health'
    setup['teacher'].get(url(st))
    assert audits[-1][0] == 'view_health' and audits[-1][2]['level'] == 'summary'
    n = len(audits)
    setup['parent'].get(murl(st))
    assert len(audits) == n  # parents reading their own child: not logged
    setup['admin'].patch(url(st), {'dietary_notes': 'x'}, format='json')
    assert audits[-1][0] == 'update' and audits[-1][2]['fields'] == ['dietary_notes']
    setup['admin'].post(f'/health/students/{st.id}/vaccinations/',
                        {'vaccine_name': 'BCG', 'date_given': '2020-01-01'}, format='json')
    assert audits[-1][0] == 'update' and 'BCG' not in str(audits[-1])


def test_audit_failure_does_not_break_request(setup, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('audit down')
    monkeypatch.setattr(health_audit, '_record_audit', boom)
    assert setup['admin'].get(url(setup['st'])).status_code == 200


# ---- alert summary service ----------------------------------------------

def test_medical_alert_summary(setup):
    st = setup['st']
    assert medical_alert_summary(st) is None
    full_record(st)
    assert medical_alert_summary(st) == {'summary': 'Severe allergy: Peanuts; Asthma'}
    assert 'SecretMed' not in str(medical_alert_summary(st)) and 'Dust' not in str(medical_alert_summary(st))
    assert medical_alert_summary(st.id) == medical_alert_summary(st)


def test_medical_alert_summary_none_when_nothing_alerting(setup):
    full_record(setup['st'], allergies=[{'name': 'Dust', 'severity': 'mild'}],
                conditions=[{'name': 'Eczema', 'alert': False}])
    assert medical_alert_summary(setup['st']) is None


def test_medical_alert_summary_org_guard(org_a, org_b, setup):
    full_record(setup['st'])
    st = setup['st']
    st.organization = org_b  # mismatched school on the instance: must not leak
    assert medical_alert_summary(st) is None


def test_query_ceilings(setup):
    st = setup['st']
    full_record(st)
    with CaptureQueriesContext(connection) as ctx:
        medical_alert_summary(st)
    assert len(ctx) <= 2
    fresh = make_student(st.organization)
    with CaptureQueriesContext(connection) as ctx:
        medical_alert_summary(fresh)
    assert len(ctx) <= 2


def test_emergency_card_primary_parent_first(org_a, setup):
    st = make_student(org_a, setup['section'])
    full_record(st)
    second = make_parent(org_a, phone='8000000001')
    link(st, second, primary=False)
    first = make_parent(org_a, phone='8000000002')
    link(st, first, primary=True)
    card = emergency_card(st)
    assert card['parents'][0]['phone'] == '8000000002'
    assert 'insurance_note' not in card and 'notes_for_staff' not in card


def test_overview_counts(org_a, setup):
    from datetime import date, timedelta
    from health.models import VaccinationRecord
    s2 = make_student(org_a, setup['section'])
    full_record(setup['st'], submitted_by_parent=True)
    VaccinationRecord.objects.create(organization=org_a, student=s2, vaccine_name='Polio',
                                     due_date=date.today() - timedelta(days=3))
    r = setup['admin'].get('/health/overview/')
    assert r.status_code == 200
    assert r.data['records_missing'] == 1
    assert r.data['unverified_parent_submissions'] == 1
    assert r.data['students_with_severe_allergies'] == 1
    assert r.data['overdue_vaccinations'] == 1
    for who in ('parent', 'teacher'):
        assert setup[who].get('/health/overview/').status_code == 403


def test_health_probe_still_works(anon_client):
    assert anon_client.get('/health/').status_code == 200
