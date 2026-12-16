"""The four end-to-end examples, plus acknowledgement, dedupe, holds, idempotency."""
import pytest

from notifications.hub import clock, engine, publish
from notifications.hub.adapters import MockProvider
from notifications.hub.adapters.base import StatusUpdate
from notifications.models import CallTask, Notification, NotificationDelivery
from tests.notifications_hub.conftest import NOW, deliveries, ist, sent, tick

pytestmark = pytest.mark.django_db

FEE = {'amount': '1000.00', 'due_date': '2026-12-20'}


def statuses(event, channel):
    return sorted(deliveries(event, channel).values_list('status', flat=True))


# ------------------------------------------------------------ 1. fee_due_soon (sev 2)

def test_fee_due_soon_whatsapp_then_sms_when_whatsapp_fails(world):
    g = world.guardian()
    MockProvider.behavior = {'whatsapp': 'fail'}
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    assert ev.severity == 2
    assert Notification.objects.filter(user=g.client.user, event_type='fee_due_soon').count() == 1  # inline in-app
    tick()
    assert [s['channel'] for s in sent()] == ['whatsapp', 'sms']      # whatsapp tried and failed, then sms fallback
    assert statuses(ev, 'whatsapp') == ['failed'] and statuses(ev, 'sms') == ['sent']
    assert deliveries(ev, 'sms').get().ladder_step == 1


def test_fee_due_soon_sms_after_wait_when_whatsapp_never_delivered(world):
    world.guardian()
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    assert [s['channel'] for s in sent()] == ['whatsapp']
    tick(300)
    assert not sent('sms')                       # not yet: the wait is 10 minutes
    tick(301)
    assert len(sent('sms')) == 1


def test_fee_due_soon_no_sms_when_whatsapp_delivered(world):
    world.guardian()
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    wa = sent('whatsapp')[0]
    engine.apply_status_update(StatusUpdate(provider='mock', provider_id=wa['provider_id'], status='delivered'))
    tick(700)
    assert not sent('sms')
    assert statuses(ev, 'whatsapp') == ['delivered']


# ------------------------------------------------------------ 2. fee_overdue 10+ days (sev 4)

def test_fee_overdue_severity_from_days():
    from notifications.hub.catalog import CATALOG
    spec = CATALOG['fee_overdue']
    assert spec.severity_for({'days_overdue': 9}) == 2 and spec.severity_for({'days_overdue': 10}) == 4


def test_fee_overdue_whatsapp_sms_then_voice_then_call_task_for_fee_desk(world):
    world.guardian()
    ev = publish('fee_overdue', student=world.student, payload={'amount': '1000.00', 'days_overdue': 12},
                 organization=world.org)
    assert ev.severity == 4
    tick()
    assert {s['channel'] for s in sent()} == {'whatsapp', 'sms'} and not sent('voice')
    tick(3600)
    assert not sent('voice')                                   # the configured wait is a day
    tick(86400)
    assert len(sent('voice')) == 1                             # unacknowledged: automated call
    assert not CallTask.all_objects.filter(event=ev).exists()
    tick(86401)
    task = CallTask.all_objects.get(event=ev)                  # still unanswered: staff follow-up
    assert task.assigned_role == 'fee_desk' and task.status == 'open'
    assert task.guardian_phone and task.contacts[0]['phone'] == task.guardian_phone
    assert Notification.objects.filter(user=world.accountant.user, event_type='call_task').exists()


def test_fee_overdue_under_10_days_is_severity_2_without_calls(world):
    world.guardian()
    ev = publish('fee_overdue', student=world.student, payload={'amount': '1000.00', 'days_overdue': 7},
                 organization=world.org)
    assert ev.severity == 2
    for _ in range(3):
        tick(86401)
    assert not sent('voice') and not CallTask.all_objects.filter(event=ev).exists()


# ------------------------------------------------------------ 3. bus_arriving (sev 3)

def test_bus_whatsapp_push_then_sms_after_two_minutes(world):
    world.guardian()
    ev = publish('bus_arriving', student=world.student, payload={'stop': 'Gandhi Chowk'}, organization=world.org)
    assert ev.severity == 3
    tick()
    assert [s['channel'] for s in sent()] == ['whatsapp']      # push has no device here -> skipped
    assert statuses(ev, 'push') == ['skipped']
    tick(100)
    assert not sent('sms')
    tick(30)
    assert len(sent('sms')) == 1


# ------------------------------------------------------------ 4. child_absent_no_leave (sev 5)

def test_absent_inside_school_hours_everything_at_once_then_repeats_and_call_tasks(world):
    world.guardian(emergency=True)
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    assert ev.severity == 5
    tick()
    assert {s['channel'] for s in sent()} == {'whatsapp', 'sms', 'voice'}
    assert statuses(ev, 'in_app') == ['delivered']
    n_voice = len(sent('voice'))
    tick(601)                                                   # voice repeat 1
    assert len(sent('voice')) == n_voice + 1
    tick(601)                                                   # voice repeat 2 (the last)
    assert len(sent('voice')) == n_voice + 2
    tick(601)
    assert len(sent('voice')) == n_voice + 2                    # no third repeat
    t1 = CallTask.all_objects.get(event=ev)                     # class teacher first
    assert t1.assigned_role == 'class_teacher' and t1.assigned_to_id == world.teacher.user.pk
    tick(901)
    roles = list(CallTask.all_objects.filter(event=ev).order_by('ladder_step').values_list('assigned_role', flat=True))
    assert roles == ['class_teacher', 'principal']              # then the principal
    tick(86400)
    assert CallTask.all_objects.filter(event=ev).count() == 2   # ladder ends, nothing more


def test_absent_outside_school_hours_voice_held_until_open(world):
    world.guardian(emergency=True)
    clock.set_now(ist(16, 18, 0))                               # Wednesday 18:00, school closed, window open
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    assert {s['channel'] for s in sent()} == {'whatsapp', 'sms'}   # messages go now (sev 5 breaks nothing)
    v = deliveries(ev, 'voice').get()
    assert v.status == 'held' and v.error_code == 'outside_school_hours'
    tick(at=ist(17, 7, 59))
    assert not sent('voice')
    tick(at=ist(17, 8, 0))                                      # school opens
    assert len(sent('voice')) == 1
    # the next step did not fire early while the call was held
    assert not deliveries(ev, ladder_step=1).exists()


def test_sev5_message_at_night_still_sent_but_sev2_waits_for_morning(world):
    world.guardian(emergency=True)
    clock.set_now(ist(16, 22, 30))
    a = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                organization=world.org)
    b = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    assert {d['channel'] for d in sent()} >= {'whatsapp', 'sms'}
    assert all(s['template_key'].startswith('kaksha_child_absent') for s in sent())   # nothing for the fee yet
    held = deliveries(b, 'whatsapp').get()
    assert held.status == 'held' and held.error_code == 'outside_message_window'
    tick(at=ist(17, 7, 0))
    assert any(s['template_key'].startswith('kaksha_fee_due') for s in sent('whatsapp'))


# ------------------------------------------------------------ acknowledgement

def test_acknowledgement_stops_everything(world):
    world.guardian(emergency=True)
    clock.set_now(ist(16, 18, 0))
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    tick(601 + 3600 * 14)                                       # voice call placed next morning
    tick(601)
    assert CallTask.all_objects.filter(event=ev).exists() or sent('voice')
    wa = deliveries(ev, 'whatsapp').get()
    engine.acknowledge_delivery(wa, 'staff')
    assert deliveries(ev, 'whatsapp').get().status == 'acknowledged'
    n = len(sent())
    for _ in range(4):
        tick(3600)
    assert len(sent()) == n
    assert not CallTask.all_objects.filter(event=ev, status__in=('open', 'in_progress')).exists()
    assert not deliveries(ev, status__in=('queued', 'held')).exists()


def test_acknowledge_before_voice_cancels_pending_voice(world):
    world.guardian(emergency=True)
    clock.set_now(ist(16, 18, 0))
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    engine.acknowledge_event(ev, 'callback')
    tick(at=ist(17, 9, 0))
    assert not sent('voice')
    assert deliveries(ev, 'voice').get().status == 'skipped'


def test_reading_the_in_app_notice_counts_as_acknowledgement(world):
    g = world.guardian(emergency=True)
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    Notification.objects.get(user=g.client.user, event_type='child_absent_no_leave').mark_as_read()
    n_voice = len(sent('voice'))
    tick(601)
    assert len(sent('voice')) == n_voice
    ev.refresh_from_db()
    assert ev.acknowledged_via == 'app_open'


# ------------------------------------------------------------ dedupe, idempotency, restart safety

def test_event_level_dedupe_within_window(world):
    world.guardian()
    a = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'}, organization=world.org)
    count = NotificationDelivery.all_objects.count()
    b = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'}, organization=world.org)
    assert a.pk == b.pk and NotificationDelivery.all_objects.count() == count
    clock.advance(21 * 3600)                                     # window is 20 hours for absences
    c = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'}, organization=world.org)
    assert c.pk != a.pk


def test_per_recipient_dedupe_across_events(world):
    from notifications.hub.catalog import CATALOG
    from notifications.hub.recipients import Recipient
    from notifications.models import NotificationEvent
    g = world.guardian()
    a = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org, subject_key='k1')
    twin = NotificationEvent.all_objects.create(organization=world.org, event_type='fee_due_soon', severity=2,
                                                student=world.student, subject_key='k1', ladder=a.ladder)
    assert engine._is_duplicate(twin, Recipient(guardian=g), 'whatsapp', CATALOG['fee_due_soon'], clock.now())
    other = NotificationEvent.all_objects.create(organization=world.org, event_type='fee_due_soon', severity=2,
                                                 student=world.student, subject_key='k2', ladder=a.ladder)
    assert not engine._is_duplicate(other, Recipient(guardian=g), 'whatsapp', CATALOG['fee_due_soon'], clock.now())


def test_worker_rerun_is_idempotent(world):
    world.guardian(emergency=True)
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    snapshot = (len(sent()), NotificationDelivery.all_objects.count(), CallTask.all_objects.count())
    tick()
    tick()
    assert (len(sent()), NotificationDelivery.all_objects.count(), CallTask.all_objects.count()) == snapshot
    tick(601)
    after = (len(sent()), NotificationDelivery.all_objects.count())
    tick()
    tick()
    assert (len(sent()), NotificationDelivery.all_objects.count()) == after


def test_escalation_is_not_duplicated_if_claimed_twice(world):
    world.guardian()
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    clock.advance(601)
    wa = deliveries(ev, 'whatsapp').get()
    assert engine.advance(wa, clock.now()) == 'escalated'
    assert engine.advance(wa, clock.now()) == 'done'
    assert deliveries(ev, 'sms').count() == 1


def test_lock_blocks_a_second_worker(world):
    from notifications.models import WorkerLock
    from django.utils import timezone
    from datetime import timedelta
    WorkerLock.objects.create(name='process_notifications', locked_until=timezone.now() + timedelta(minutes=1),
                              holder='other')
    clock.reset()
    assert engine.run_once()['locked'] is True
    WorkerLock.objects.filter(name='process_notifications').update(locked_until=timezone.now() - timedelta(minutes=1))
    assert engine.run_once()['locked'] is False


def test_retriable_provider_error_is_retried_then_succeeds(world):
    world.guardian()
    MockProvider.behavior = {'whatsapp': 'retry'}
    ev = publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()
    d = deliveries(ev, 'whatsapp').get()
    assert d.status == 'queued' and d.send_attempts == 1
    MockProvider.behavior = {}
    tick(61)
    assert statuses(ev, 'whatsapp') == ['sent']


def test_provider_exception_does_not_crash_the_worker(world):
    world.guardian()
    MockProvider.behavior = {'whatsapp': 'exception'}
    ev = publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()
    assert deliveries(ev, 'whatsapp').get().error_code == 'adapter_exception'


def test_events_for_a_disabled_school_do_nothing(org_a, make_client):
    from tests.notifications_hub.conftest import World
    w = World(org_a, make_client)
    w.guardian()
    assert publish('fee_due_soon', student=w.student, payload=dict(FEE), organization=org_a) is None
    assert not NotificationDelivery.all_objects.exists()


def test_disabling_the_hub_midway_skips_queued_deliveries(world):
    from notifications.models import HubSettings
    world.guardian()
    ev = publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    HubSettings.all_objects.filter(organization=world.org).update(enabled=False)
    tick()
    assert not sent() and statuses(ev, 'whatsapp') == ['skipped']


def test_management_command_runs_once_and_reports(world):
    from io import StringIO
    from django.core.management import call_command
    world.guardian()
    publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    out = StringIO()
    call_command('process_notifications', '--once', stdout=out)
    assert 'Processed' in out.getvalue() and len(sent('whatsapp')) == 1
    out = StringIO()
    call_command('process_notifications', '--once', '--org', 'no-such', stderr=out, stdout=out)
    assert 'Unknown school' in out.getvalue()
