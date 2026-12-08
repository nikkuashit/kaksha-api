"""Regression tests: conduct log (3.5 a-c, H7)."""
import pytest

from conduct.models import BehaviourEntry
from tenants.models import AuditLog
from .health_helpers import *  # noqa

LIST = '/conduct/entries/'
PRIVATE = 'PRIVATE-NOTE-FIX-77'


def rows(r):
    return r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data


@pytest.fixture
def world(org_a, make_client):
    section = make_section(org_a)
    student = make_student(org_a, section)
    return dict(
        org=org_a, section=section, student=student,
        admin=make_client(org_a, 'school_admin'),
        counsellor=make_client(org_a, 'counsellor'),
        teacher=teacher_client(org_a, make_client, class_teacher_for=section),
    )


def mk(world, **kw):
    data = dict(organization=world['org'], student=world['student'], entry_type='discipline', severity='medium',
                title='Fight', description='d', occurred_on='2026-01-05', private_notes='', visible_to_parents=False)
    data.update(kw)
    return BehaviourEntry.objects.create(**data)


# ---- 3.5a
def test_3_5a_teacher_empty_private_notes_does_not_wipe(world):
    e = mk(world, private_notes=PRIVATE, author=world['teacher'].user)
    r = world['teacher'].patch(f'{LIST}{e.id}/', {'private_notes': '', 'title': 'Renamed'}, format='json')
    assert r.status_code == 200, r.content
    e.refresh_from_db()
    assert e.private_notes == PRIVATE and e.title == 'Renamed'
    assert 'private_notes' not in r.data
    # a non-empty value from the teacher is still refused
    r = world['teacher'].patch(f'{LIST}{e.id}/', {'private_notes': 'x'}, format='json')
    assert r.status_code == 400
    # privileged users can still clear them
    assert world['admin'].patch(f'{LIST}{e.id}/', {'private_notes': ''}, format='json').status_code == 200
    e.refresh_from_db()
    assert e.private_notes == ''


def test_3_5a_teacher_create_with_empty_notes_ok(world):
    r = world['teacher'].post(LIST, dict(student=str(world['student'].id), entry_type='discipline', severity='low',
                                         title='Late', private_notes='', occurred_on='2026-01-06'), format='json')
    assert r.status_code == 201, r.content


# ---- 3.5b
def test_3_5b_soft_deleted_student_entries_hidden(world):
    e = mk(world)
    other = make_student(world['org'], world['section'])
    mk(world, student=other, title='Other')
    assert len(rows(world['admin'].get(LIST))) == 2
    assert world['admin'].get('/conduct/summary/').json()['total'] == 2
    other.soft_delete()
    assert [x['title'] for x in rows(world['admin'].get(LIST))] == ['Fight']
    assert [x['title'] for x in rows(world['teacher'].get(LIST))] == ['Fight']
    assert world['admin'].get('/conduct/summary/').json()['total'] == 1
    assert world['teacher'].get('/conduct/summary/').json()['total'] == 1
    gone = BehaviourEntry.all_objects.get(student=other)
    assert world['admin'].get(f'{LIST}{gone.id}/').status_code == 404
    assert world['admin'].get(f'{LIST}{e.id}/').status_code == 200


# ---- 3.5c
@pytest.mark.parametrize('title', ['<b></b>', '<script></script>', '  <i> </i> ', '', '   '])
def test_3_5c_markup_only_title_rejected(world, title):
    r = world['admin'].post(LIST, dict(student=str(world['student'].id), entry_type='discipline', severity='low',
                                       title=title, occurred_on='2026-01-06'), format='json')
    assert r.status_code == 400 and 'title' in r.data, r.content
    assert not BehaviourEntry.all_objects.exists()


def test_3_5c_title_sanitised_and_patch_blank_rejected(world):
    r = world['admin'].post(LIST, dict(student=str(world['student'].id), entry_type='discipline', severity='low',
                                       title='<b>Late</b>', occurred_on='2026-01-06', description='<i></i>'),
                            format='json')
    assert r.status_code == 201 and r.data['title'] == 'Late' and r.data['description'] == ''
    assert world['admin'].patch(f"{LIST}{r.data['id']}/", {'title': '<b></b>'}, format='json').status_code == 400


# ---- H7
def audit_rows():
    return AuditLog.objects.filter(action='view_behaviour')


def test_h7_list_writes_one_audit_row_with_sensitive_count(world):
    mk(world, entry_type='counsellor', title='C1')
    mk(world, private_notes=PRIVATE, title='D1')
    mk(world, title='Plain')
    r = world['admin'].get(LIST)
    assert len(rows(r)) == 3
    logged = list(audit_rows())
    assert len(logged) == 1
    extra = logged[0].changes['extra']
    assert extra['sensitive_entries'] == 2 and extra['returned_entries'] == 3 and extra['scope'] == 'list'
    dump = str(logged[0].changes) + logged[0].object_repr
    assert PRIVATE not in dump and str(world['student'].id) not in dump
    assert logged[0].user_id == world['admin'].profile.id


def test_h7_no_audit_when_nothing_sensitive_returned(world):
    mk(world, title='Plain')
    world['admin'].get(LIST)
    assert audit_rows().count() == 0
    # filtered list that excludes the sensitive rows does not audit either
    mk(world, entry_type='counsellor', title='C1')
    world['admin'].get(LIST, {'entry_type': 'discipline'})
    assert audit_rows().count() == 0
    world['counsellor'].get(LIST)
    assert audit_rows().count() == 1


def test_h7_teacher_list_with_private_notes_row_is_audited_once(world):
    mk(world, private_notes=PRIVATE, title='D1')
    mk(world, private_notes=PRIVATE, title='D2')
    world['teacher'].get(LIST)
    logged = list(audit_rows())
    assert len(logged) == 1 and logged[0].changes['extra']['sensitive_entries'] == 2


def test_h7_retrieve_audit_unchanged(world):
    e = mk(world, entry_type='counsellor')
    world['admin'].get(f'{LIST}{e.id}/')
    assert audit_rows().filter(object_id=str(e.id)).count() == 1
