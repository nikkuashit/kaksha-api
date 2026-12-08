"""Behaviour & counselling log: role matrix, field-level privacy, tenancy, audit, soft delete."""
import pytest

from conduct.models import BehaviourEntry
from tenants.models import AuditLog
from .health_helpers import *  # noqa

LIST = '/conduct/entries/'
PRIVATE = 'PRIVATE-COUNSEL-NOTE-42'


def rows(r):
    return r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data


def detail(pk):
    return f'/conduct/entries/{pk}/'


@pytest.fixture
def world(org_a, org_b, make_client):
    section = make_section(org_a)
    student = make_student(org_a, section)
    other_student = make_student(org_a, make_section(org_a))
    return dict(
        section=section, student=student, other_student=other_student,
        admin=make_client(org_a, 'school_admin'),
        counsellor=make_client(org_a, 'counsellor'),
        teacher=teacher_client(org_a, make_client, class_teacher_for=section),
        other_teacher=make_client(org_a, 'school_staff'),
        parent=parent_client(org_a, make_client, student),
        other_parent=parent_client(org_a, make_client, other_student),
        student_user=make_client(org_a, 'student'),
        clerk=make_client(org_a, 'clerk'), accountant=make_client(org_a, 'accountant'),
        nurse=make_client(org_a, 'nurse'), driver=make_client(org_a, 'driver'),
        admin_b=make_client(org_b, 'school_admin'),
    )


def mk(world, **kw):
    data = dict(organization=world['student'].organization, student=world['student'],
                entry_type='discipline', severity='medium', title='Fight', description='d',
                occurred_on='2026-01-05', private_notes=PRIVATE, visible_to_parents=False)
    data.update(kw)
    return BehaviourEntry.objects.create(**data)


def payload(world, **kw):
    d = dict(student=str(world['student'].id), entry_type='discipline', severity='low',
             title='Late to class', description='x', occurred_on='2026-01-06')
    d.update(kw)
    return d


def test_admin_and_counsellor_create_and_see_private_notes(world):
    for who in ('admin', 'counsellor'):
        r = world[who].post(LIST, payload(world, entry_type='counsellor', private_notes=PRIVATE), format='json')
        assert r.status_code == 201, r.content
        assert r.data['private_notes'] == PRIVATE
    assert len(rows(world['counsellor'].get(LIST))) == 2


def test_teacher_cannot_write_private_notes_or_counsellor_entries(world):
    t = world['teacher']
    r = t.post(LIST, payload(world, private_notes='x'), format='json')
    assert r.status_code == 400 and 'private_notes' in r.data
    r = t.post(LIST, payload(world, entry_type='counsellor'), format='json')
    assert r.status_code == 400
    r = t.post(LIST, payload(world), format='json')
    assert r.status_code == 201
    assert 'private_notes' not in r.data


def test_teacher_cannot_add_for_student_they_do_not_teach(world):
    r = world['teacher'].post(LIST, payload(world, student=str(world['other_student'].id)), format='json')
    assert r.status_code == 403


def test_teacher_list_hides_private_notes_counsellor_entries_and_other_classes(world):
    mk(world)
    mk(world, entry_type='counsellor', title='Session')
    mk(world, student=world['other_student'], title='Elsewhere')
    r = world['teacher'].get(LIST)
    rows = r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data
    assert [x['title'] for x in rows] == ['Fight']
    assert PRIVATE not in r.content.decode()
    assert world['other_teacher'].get(LIST).status_code == 200
    rows2 = world['other_teacher'].get(LIST).data
    rows2 = rows2['results'] if isinstance(rows2, dict) and 'results' in rows2 else rows2
    assert rows2 == []


def test_teacher_edits_only_own_entries(world):
    mine = world['teacher'].post(LIST, payload(world), format='json').data['id']
    other = mk(world)
    assert world['teacher'].patch(detail(mine), {'title': 'New'}, format='json').status_code == 200
    assert world['teacher'].patch(detail(other.id), {'title': 'New'}, format='json').status_code == 403
    assert world['teacher'].delete(detail(other.id)).status_code == 403
    assert world['counsellor'].patch(detail(other.id), {'title': 'Edited'}, format='json').status_code == 200


@pytest.mark.parametrize('who', ['clerk', 'accountant', 'nurse', 'driver', 'student_user', 'parent'])
def test_other_roles_blocked_from_log(world, who):
    mk(world, visible_to_parents=True)
    c = world[who]
    assert c.get(LIST).status_code == 403
    assert c.post(LIST, payload(world), format='json').status_code == 403


def test_parent_sees_only_shared_entries_without_private_fields(world):
    mk(world, title='Hidden', visible_to_parents=False)
    mk(world, title='Shared', visible_to_parents=True, follow_up='Meet parent')
    url = f'/conduct/my-children/{world["student"].id}/'
    r = world['parent'].get(url)
    assert r.status_code == 200
    assert [x['title'] for x in r.data] == ['Shared']
    body = r.content.decode()
    assert PRIVATE not in body and 'private_notes' not in body and 'visible_to_parents' not in body
    assert world['other_parent'].get(url).status_code == 404
    assert world['student_user'].get(url).status_code == 404
    assert world['teacher'].get(url).status_code == 404
    assert world['admin'].get(url).status_code == 404


def test_tenant_isolation(world, org_a, org_b, make_client):
    e = mk(world)
    # admin of B sees nothing from A, and cannot touch it
    assert rows(world['admin_b'].get(LIST)) == []
    assert world['admin_b'].get(detail(e.id)).status_code == 404
    assert world['admin_b'].delete(detail(e.id)).status_code == 404
    # admin of A asking for school B's header
    cross = make_client(org_a, 'school_admin', header_org=org_b)
    assert cross.get(LIST).status_code == 403
    # cannot create an entry for a student of another school
    r = world['admin_b'].post(LIST, payload(world), format='json')
    assert r.status_code == 400


def test_soft_delete_and_audit(world):
    r = world['counsellor'].post(LIST, payload(world, private_notes=PRIVATE), format='json')
    pk = r.data['id']
    assert world['counsellor'].delete(detail(pk)).status_code == 204
    row = BehaviourEntry.all_objects.get(pk=pk)
    assert row.deleted_at is not None
    assert world['counsellor'].get(detail(pk)).status_code == 404
    actions = set(AuditLog.objects.filter(object_id=pk).values_list('action', flat=True))
    assert {'create', 'delete'} <= actions
    dump = str(list(AuditLog.objects.filter(object_id=pk).values_list('changes', flat=True)))
    assert PRIVATE not in dump


def test_viewing_counsellor_entry_is_audited(world):
    e = mk(world, entry_type='counsellor')
    assert world['admin'].get(detail(e.id)).status_code == 200
    assert AuditLog.objects.filter(object_id=str(e.id), action='view_behaviour').exists()


def test_filters(world):
    mk(world, title='A', severity='high')
    mk(world, title='B', entry_type='achievement', severity='')
    r = world['admin'].get(LIST, {'entry_type': 'achievement'})
    rows = r.data['results'] if isinstance(r.data, dict) and 'results' in r.data else r.data
    assert [x['title'] for x in rows] == ['B']


def test_alert_summary_hook(world):
    from conduct.services import behaviour_alert_summary
    assert behaviour_alert_summary(world['student']) is None
    import datetime
    from django.utils import timezone
    mk(world, occurred_on=timezone.localdate() - datetime.timedelta(days=2))
    assert '1 discipline incident' in behaviour_alert_summary(world['student'])['summary']
    assert PRIVATE not in str(behaviour_alert_summary(world['student']))
