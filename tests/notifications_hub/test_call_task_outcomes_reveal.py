"""Call tasks: five stored outcomes, masked numbers by default, audited reveal."""
import pytest

from notifications.models import CallTask
from tenants.models import AuditLog
from tests.notifications_hub.test_api import call, make_task_event

pytestmark = pytest.mark.django_db


def complete(world, task, outcome, notes='spoke'):
    call(world.teacher, 'post', f'/call-tasks/{task.id}/claim/')
    return call(world.teacher, 'post', f'/call-tasks/{task.id}/complete/', {'notes': notes, 'outcome': outcome})


@pytest.mark.parametrize('outcome', ['reached', 'no_answer', 'wrong_number', 'promised_to_pay', 'other', 'unreachable'])
def test_every_outcome_is_stored_as_chosen(world, outcome):
    ev, task = make_task_event(world)
    r = complete(world, task, outcome)
    assert r.status_code == 200 and r.json()['outcome'] == outcome
    task.refresh_from_db()
    assert task.outcome == outcome and task.status == 'done'


@pytest.mark.parametrize('outcome,escalates,acknowledged', [
    ('reached', False, True), ('no_answer', True, False), ('wrong_number', True, False),
    ('unreachable', True, False), ('promised_to_pay', False, False), ('other', False, False),
])
def test_outcome_drives_what_happens_next(world, outcome, escalates, acknowledged):
    ev, task = make_task_event(world)
    complete(world, task, outcome)
    ev.refresh_from_db()
    assert (ev.acknowledged_at is not None) is acknowledged
    assert CallTask.all_objects.filter(event=ev, ladder_step=3).exists() is escalates


def test_unknown_outcome_is_refused_with_the_valid_list(world):
    ev, task = make_task_event(world)
    r = complete(world, task, 'maybe')
    assert r.status_code == 400 and 'no_answer' in r.json()['detail'] and 'promised_to_pay' in r.json()['detail']


def test_list_and_actions_show_masked_numbers_only(world):
    ev, task = make_task_event(world)
    row = call(world.teacher, 'get', '/call-tasks/').json()['results'][0]
    assert row['phone_masked'] is True
    assert row['guardian_phone'] == '*' * (len(task.guardian_phone) - 4) + task.guardian_phone[-4:]
    assert all('*' in c['phone'] and c['phone'] != c.get('full') for c in row['contacts'])
    assert task.guardian_phone not in str(row)
    claimed = call(world.teacher, 'post', f'/call-tasks/{task.id}/claim/').json()
    assert task.guardian_phone not in str(claimed)


def test_reveal_returns_the_numbers_and_writes_an_audit_row(world):
    ev, task = make_task_event(world)
    before = AuditLog.objects.filter(action='call_task_reveal').count()
    r = call(world.teacher, 'post', f'/call-tasks/{task.id}/reveal/')
    assert r.status_code == 200
    body = r.json()
    assert body['guardian_phone'] == task.guardian_phone and body['contacts'][0]['phone'] == task.contacts[0]['phone']
    assert AuditLog.objects.filter(action='call_task_reveal').count() == before + 1
    log = AuditLog.objects.filter(action='call_task_reveal').latest('created_at')
    assert log.changes['extra']['contacts'] >= 1 and task.guardian_phone not in str(log.changes)


def test_reveal_is_limited_to_people_who_can_see_the_task_and_open_tasks(world, world_b, make_client, anon_client):
    ev, task = make_task_event(world)
    url = f'/call-tasks/{task.id}/reveal/'
    assert call(make_client(world.org, 'school_staff'), 'post', url).status_code == 404       # not theirs
    assert call(make_client(world_b.org, 'school_admin'), 'post', url).status_code == 404     # another school
    assert call(make_client(world.org, 'parent'), 'post', url).status_code == 403
    assert call(anon_client, 'post', url).status_code in (401, 403)
    assert call(world.principal, 'post', url).status_code == 200
    complete(world, task, 'reached')
    assert call(world.teacher, 'post', url).status_code == 409                                  # closed: no more numbers
