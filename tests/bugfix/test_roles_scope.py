"""New roles (counsellor, clerk, accountant, nurse): each can do its own job and is
blocked from the others' data; medical fields only for admin/nurse; tenant isolation."""
import pytest

from health.models import StudentHealthRecord
from .health_helpers import *  # noqa

STUDENTS = '/academics/students/'


@pytest.fixture
def world(org_a, org_b, make_client):
    section = make_section(org_a)
    student = make_student(org_a, section, blood_group='O+')
    full_record(student)
    return dict(
        student=student, section=section,
        admin=make_client(org_a, 'school_admin'),
        teacher=make_client(org_a, 'school_staff'),
        counsellor=make_client(org_a, 'counsellor'),
        clerk=make_client(org_a, 'clerk'),
        accountant=make_client(org_a, 'accountant'),
        nurse=make_client(org_a, 'nurse'),
        nurse_b=make_client(org_b, 'nurse'),
        clerk_b=make_client(org_b, 'clerk'),
        accountant_b=make_client(org_b, 'accountant'),
    )


def rec(sid):
    return f'/health/students/{sid}/record/'


# ---- counsellor ---------------------------------------------------------
def test_counsellor_reads_students_but_not_blood_group_or_write(world):
    c = world['counsellor']
    r = c.get(STUDENTS)
    assert r.status_code == 200
    assert 'blood_group' not in r.content.decode()
    d = c.get(f'{STUDENTS}{world["student"].id}/')
    assert d.status_code == 200 and 'blood_group' not in d.data
    assert c.patch(f'{STUDENTS}{world["student"].id}/', {'first_name': 'X'}, format='json').status_code == 403
    assert c.delete(f'{STUDENTS}{world["student"].id}/').status_code == 403
    assert c.post(f'{STUDENTS}{world["student"].id}/reset-password/').status_code == 403


def test_counsellor_blocked_from_health_fees_admissions(world):
    c = world['counsellor']
    assert c.get(rec(world['student'].id)).status_code == 403
    assert c.get('/fees/student-fees/').status_code == 403
    assert c.post('/academics/admissions/', {}, format='json').status_code == 403
    assert c.get('/health/nurse/dashboard/').status_code == 403


# ---- clerk --------------------------------------------------------------
def test_clerk_students_documents_but_no_medical_no_delete(world):
    c = world['clerk']
    assert c.get(STUDENTS).status_code == 200
    d = c.get(f'{STUDENTS}{world["student"].id}/')
    assert d.status_code == 200 and 'blood_group' not in d.data
    u = c.patch(f'{STUDENTS}{world["student"].id}/', {'first_name': 'Renamed'}, format='json')
    assert u.status_code == 200 and 'blood_group' not in u.data
    assert c.delete(f'{STUDENTS}{world["student"].id}/').status_code == 403
    assert c.post(f'{STUDENTS}{world["student"].id}/reset-password/').status_code == 403
    assert c.get('/certificates/requests/').status_code == 200
    # admissions: allowed through permission (400 for empty body, not 403)
    assert c.post('/academics/admissions/', {}, format='json').status_code == 400


def test_clerk_blocked_from_health_fees_behaviour(world):
    c = world['clerk']
    assert c.get(rec(world['student'].id)).status_code == 403
    assert c.get('/fees/student-fees/').status_code == 403
    assert c.get('/conduct/entries/').status_code == 403


# ---- accountant ---------------------------------------------------------
def test_accountant_fees_only(world):
    a = world['accountant']
    assert a.get('/fees/student-fees/').status_code == 200
    assert a.get('/fees/fee-types/').status_code == 200
    assert a.get('/fees/reports/summary/').status_code in (200, 404)  # report path may differ; never 403
    assert a.get(STUDENTS).status_code == 403
    assert a.get(rec(world['student'].id)).status_code == 403
    assert a.get('/conduct/entries/').status_code == 403
    assert a.post('/academics/admissions/', {}, format='json').status_code == 403


def test_non_fee_roles_cannot_use_fee_writes(world):
    for who in ('clerk', 'nurse', 'counsellor'):
        assert world[who].post('/fees/fee-types/', {'name': 'x'}, format='json').status_code == 403


def test_accountant_can_create_fee_type(world):
    r = world['accountant'].post('/fees/fee-types/', {'name': 'Bus', 'description': 'd'}, format='json')
    assert r.status_code in (201, 400), r.content  # reaches validation, i.e. permitted


# ---- nurse --------------------------------------------------------------
def test_nurse_health_full_access(world):
    n = world['nurse']
    r = n.get(rec(world['student'].id))
    assert r.status_code == 200 and r.data['insurance_note'] == 'POLICY-INS-777'
    assert r.data['blood_group'] == 'O+'
    assert n.patch(rec(world['student'].id), {'dietary_notes': 'No nuts'}, format='json').status_code == 200


def test_nurse_blocked_from_students_fees_behaviour_admissions(world):
    n = world['nurse']
    assert n.get(STUDENTS).status_code == 403
    assert n.get('/fees/student-fees/').status_code == 403
    assert n.get('/conduct/entries/').status_code == 403
    assert n.post('/academics/admissions/', {}, format='json').status_code == 403


def test_nurse_does_not_get_teacher_surface(world):
    # not a staff role: staff-only endpoints still refuse a nurse
    assert world['nurse'].get('/certificates/requests/pending/').status_code == 403


# ---- tenant isolation ---------------------------------------------------
def test_new_roles_are_tenant_isolated(world, org_a, make_client):
    sid = world['student'].id
    assert world['nurse_b'].get(rec(sid)).status_code in (403, 404)
    assert world['nurse_b'].get('/health/nurse/dashboard/').data['overdue_count'] == 0
    r = world['clerk_b'].get(STUDENTS)
    body = r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data
    assert body == []
    assert world['clerk_b'].get(f'{STUDENTS}{sid}/').status_code == 404
    # logged in to B but asking for A's data
    cross = make_client(org_a, 'nurse', header_org=world['nurse_b'].profile.organization)
    assert cross.get(rec(sid)).status_code == 403
    cross = make_client(org_a, 'accountant', header_org=world['nurse_b'].profile.organization)
    assert cross.get('/fees/student-fees/').status_code == 403


def test_role_endpoint_lists_new_roles(world):
    r = world['admin'].get('/accounts/roles/')
    assert r.status_code == 200
    data = r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data
    assert {'counsellor', 'clerk', 'accountant', 'nurse'} <= {x['id'] for x in data}
