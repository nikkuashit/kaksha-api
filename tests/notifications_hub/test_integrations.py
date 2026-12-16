"""Existing senders on the hub: fee reminders, absence alerts, bus arrival. Off = legacy, on = hub."""
from datetime import date, timedelta
from unittest import mock

import pytest
from django.utils import timezone

from academics.models import Attendance, AttendanceSettings
from communications.models import SMSLog
from fees import reminders
from fees.models import FeeReminderLog, FeeReminderSettings
from notifications.hub import clock
from notifications.hub.leave import register_leave_checker, _checkers
from notifications.models import HubSettings, Notification, NotificationEvent
from tests.bugfix.money_helpers import link_parent, make_fee
from tests.notifications_hub.conftest import NOW, deliveries, enable_hub, sent, tick

pytestmark = pytest.mark.django_db
TODAY = date(2026, 12, 16)


def fee_world(org, make_client, due_in, hub=True):
    if hub:
        enable_hub(org)
    FeeReminderSettings.all_objects.update_or_create(organization=org, defaults=dict(enabled=True, send_sms=True))
    fee = make_fee(org)
    fee.due_date = TODAY + timedelta(days=due_in)
    fee.status = 'pending'
    fee.save()
    parent = make_client(org, 'parent')
    link_parent(org, parent.profile, fee.student)
    return fee, parent


def run(org, **kw):
    return reminders.run_reminders(org, today=TODAY, **kw)


# ------------------------------------------------------------ fees

def test_hub_off_keeps_the_legacy_path(org_a, make_client):
    fee, parent = fee_world(org_a, make_client, 3, hub=False)
    r = run(org_a)
    assert r['sent'] == 1
    assert Notification.objects.filter(user=parent.user, event_type='fee_reminder').count() == 1
    assert not NotificationEvent.all_objects.exists()
    assert SMSLog.objects.count() == 1                       # legacy "recorded only" SMS row


def test_hub_on_fee_reminder_uses_the_hub_and_keeps_in_app_text_and_idempotency(org_a, make_client):
    fee, parent = fee_world(org_a, make_client, 3)
    r = run(org_a)
    assert r['sent'] == 1 and r['failed'] == 0
    n = Notification.objects.get(user=parent.user, event_type='fee_reminder')     # same in-app notice as before
    assert n.title.startswith('Fee reminder:') and n.related_model == 'StudentFee' and n.related_object_id == fee.pk
    ev = NotificationEvent.all_objects.get()
    assert ev.event_type == 'fee_due_soon' and ev.subject_key == f'{fee.pk}:before_3' and ev.source == 'fee_reminder'
    assert FeeReminderLog.all_objects.filter(student_fee=fee, stage='before_3', channel='in_app', success=True).exists()
    assert SMSLog.objects.count() == 0                         # the hub, not the recorded-only log, owns SMS now
    assert run(org_a)['sent'] == 0                             # idempotent
    assert NotificationEvent.all_objects.count() == 1
    clock.set_now(NOW)
    tick()
    assert len(sent('whatsapp')) == 1
    assert 'Rs 1,000.00' in sent('whatsapp')[0]['body'] or '1,000.00' in sent('whatsapp')[0]['body']


def test_hub_overdue_stage_maps_to_fee_overdue_and_severity_from_days(org_a, make_client):
    fee, parent = fee_world(org_a, make_client, -14)
    run(org_a)
    ev = NotificationEvent.all_objects.get()
    assert ev.event_type == 'fee_overdue' and ev.payload['days_overdue'] == 14 and ev.severity == 4
    fee2, _ = fee_world(org_a, make_client, -7)
    run(org_a)
    assert NotificationEvent.all_objects.filter(event_type='fee_overdue', severity=2).count() == 1


def test_send_sms_flag_off_removes_sms_from_the_ladder(org_a, make_client):
    fee, parent = fee_world(org_a, make_client, 3)
    FeeReminderSettings.all_objects.filter(organization=org_a).update(send_sms=False)
    run(org_a)
    ev = NotificationEvent.all_objects.get()
    assert all('sms' not in s['channels'] for s in ev.ladder)
    tick()
    tick(700)
    assert not sent('sms') and len(sent('whatsapp')) == 1


def test_send_sms_flag_on_for_a_school_whose_policy_dropped_sms_adds_it(org_a, make_client):
    from notifications.models import NotificationPolicy
    fee, parent = fee_world(org_a, make_client, 3)
    NotificationPolicy.all_objects.create(organization=org_a, event_type='fee_due_soon',
                                          ladder=[{'channels': ['in_app', 'whatsapp'], 'wait_seconds': 60}])
    run(org_a)
    ev = NotificationEvent.all_objects.get()
    assert ev.ladder[-1]['channels'] == ['sms']


def test_hub_on_with_no_reachable_guardian_is_skipped_and_retried_later(org_a, make_client):
    enable_hub(org_a)
    FeeReminderSettings.all_objects.create(organization=org_a, enabled=True)
    fee = make_fee(org_a)
    fee.due_date = TODAY + timedelta(days=3)
    fee.status = 'pending'
    fee.save()
    r = run(org_a)
    assert r['sent'] == 0 and r['skipped'] == 1
    assert not FeeReminderLog.all_objects.filter(success=True).exists()
    parent = make_client(org_a, 'parent')
    link_parent(org_a, parent.profile, fee.student)
    assert run(org_a)['sent'] == 1


def test_dry_run_under_the_hub_sends_nothing(org_a, make_client):
    fee_world(org_a, make_client, 3)
    r = run(org_a, dry_run=True)
    assert r['qualifying'] == 1 and r['sent'] == 0 and not NotificationEvent.all_objects.exists()


def test_other_school_on_the_hub_does_not_change_this_school(org_a, org_b, make_client):
    fee_world(org_a, make_client, 3, hub=False)
    enable_hub(org_b)
    run(org_a)
    assert not NotificationEvent.all_objects.exists()
    assert SMSLog.objects.filter(organization=org_a).count() == 1


# ------------------------------------------------------------ absence

@pytest.fixture
def absence(world):
    g = world.guardian(emergency=True)
    AttendanceSettings.all_objects.create(organization=world.org, notify_parents_on_absent=True)
    return world, g


def mark_absent(world):
    return Attendance.objects.create(student=world.student, section=world.section,
                                     academic_year=world.section.academic_year, date=TODAY, status='absent')


def test_absence_on_the_hub_publishes_no_leave_event_and_skips_the_legacy_push(absence):
    world, g = absence
    with mock.patch('notifications.signals.send_absence_notification') as legacy_push, \
         mock.patch('notifications.signals.FCMService.is_available', return_value=True):
        mark_absent(world)
    legacy_push.assert_not_called()
    ev = NotificationEvent.all_objects.get()
    assert ev.event_type == 'child_absent_no_leave' and ev.severity == 5 and ev.source == 'attendance'
    n = Notification.objects.get(user=g.client.user)
    assert n.event_type == 'attendance_absent' and n.title == 'Absence recorded' and n.priority == 'high'
    assert 'was marked absent on December 16, 2026' in n.body
    clock.set_now(NOW)
    tick()
    assert {s['channel'] for s in sent()} == {'whatsapp', 'sms', 'voice'}


def test_absence_with_a_leave_on_record_is_informational_and_never_calls(absence):
    world, g = absence
    checker = register_leave_checker(lambda student, day: student.pk == world.student.pk)
    try:
        mark_absent(world)
    finally:
        _checkers.remove(checker)
    ev = NotificationEvent.all_objects.get()
    assert ev.event_type == 'child_absent_with_leave_info' and ev.severity == 2
    tick()
    tick(3600 * 30)
    assert not sent('voice')


def test_absence_setting_off_still_means_no_notice_on_the_hub(absence):
    world, g = absence
    AttendanceSettings.all_objects.filter(organization=world.org).update(notify_parents_on_absent=False)
    mark_absent(world)
    assert not NotificationEvent.all_objects.exists() and not Notification.objects.exists()


def test_absence_hub_off_is_exactly_the_legacy_behaviour(org_a, make_client):
    from tests.notifications_hub.conftest import World
    w = World(org_a, make_client)
    g = w.guardian(emergency=True)
    AttendanceSettings.all_objects.create(organization=org_a, notify_parents_on_absent=True)
    mark_absent(w)
    assert not NotificationEvent.all_objects.exists()
    assert Notification.objects.get(user=g.client.user).event_type == 'attendance_absent'


def test_absence_marked_twice_the_same_day_makes_one_event(absence):
    world, g = absence
    a = mark_absent(world)
    Attendance.objects.filter(pk=a.pk).delete()
    mark_absent(world)
    assert NotificationEvent.all_objects.count() == 1


# ------------------------------------------------------------ bus

@pytest.fixture
def bus(world):
    from transport.models import BusStop, Driver, Route, RouteStop, StudentStopAssignment, Trip, Vehicle
    org = world.org
    vehicle = Vehicle.all_objects.create(organization=org, vehicle_number='A-BUS1', seating_capacity=40)
    stop = BusStop.all_objects.create(organization=org, name='Gandhi Chowk', code='GC1', latitude='22.7', longitude='82.7')
    driver = Driver.all_objects.create(organization=org, first_name='D', last_name='A', phone='9100000000',
                                       email='d@example.com', role='driver', assigned_vehicle=vehicle)
    route = Route.all_objects.create(organization=org, name='R', code='R1', vehicle=vehicle, driver=driver)
    rs = RouteStop.objects.create(route=route, bus_stop=stop, sequence=1)
    trip = Trip.objects.create(route=route, date=date.today(), trip_type='pickup', driver=driver, vehicle=vehicle,
                               status='in_progress')
    StudentStopAssignment.objects.create(student=world.student, academic_year=world.section.academic_year,
                                         pickup_stop=stop, pickup_route=route)
    return world, trip, rs


def arrive(trip, rs):
    from transport.models import TripStopLog
    return TripStopLog.objects.create(trip=trip, route_stop=rs, arrival_time=timezone.now())


def test_bus_arrival_on_the_hub_publishes_bus_arriving_once(bus):
    world, trip, rs = bus
    g = world.guardian()
    with mock.patch('notifications.fcm_service.send_bus_arrival_notification') as legacy:
        log = arrive(trip, rs)
        log.passengers_boarded = 2
        log.save()
    legacy.assert_not_called()
    ev = NotificationEvent.all_objects.get()
    assert ev.event_type == 'bus_arriving' and ev.payload['stop'] == 'Gandhi Chowk' and ev.severity == 3
    tick()
    assert len(sent('whatsapp')) == 1 and 'Gandhi Chowk' in sent('whatsapp')[0]['body']


def test_bus_preferences_are_honoured(bus):
    from notifications.models import BusNotificationPreference
    world, trip, rs = bus
    g = world.guardian()
    BusNotificationPreference.objects.create(user=g.client.user, student=world.student, notify_on_arrival=False)
    arrive(trip, rs)
    ev = NotificationEvent.all_objects.get()
    assert not deliveries(ev).exists()


def test_bus_pref_without_sms_drops_the_sms_fallback(bus):
    from notifications.models import BusNotificationPreference
    world, trip, rs = bus
    g = world.guardian()
    BusNotificationPreference.objects.create(user=g.client.user, student=None, notify_via_sms=False,
                                             notify_via_push=False)
    arrive(trip, rs)
    ev = NotificationEvent.all_objects.get()
    assert [d.channel for d in deliveries(ev)] == ['whatsapp']
    tick()
    tick(200)
    assert not sent('sms')


def test_bus_hub_off_uses_the_legacy_push(org_a, make_client):
    from tests.notifications_hub.conftest import World
    w = World(org_a, make_client)
    w.guardian()
    from transport.models import BusStop, Driver, Route, RouteStop, StudentStopAssignment, Trip, Vehicle
    vehicle = Vehicle.all_objects.create(organization=org_a, vehicle_number='L-BUS1', seating_capacity=40)
    stop = BusStop.all_objects.create(organization=org_a, name='S', code='S1', latitude='22.7', longitude='82.7')
    driver = Driver.all_objects.create(organization=org_a, first_name='D', last_name='A', phone='9100000001',
                                       email='d2@example.com', role='driver', assigned_vehicle=vehicle)
    route = Route.all_objects.create(organization=org_a, name='R', code='R2', vehicle=vehicle, driver=driver)
    rs = RouteStop.objects.create(route=route, bus_stop=stop, sequence=1)
    trip = Trip.objects.create(route=route, date=date.today(), trip_type='pickup', driver=driver, vehicle=vehicle,
                               status='in_progress')
    StudentStopAssignment.objects.create(student=w.student, academic_year=w.section.academic_year,
                                         pickup_stop=stop, pickup_route=route)
    with mock.patch('notifications.fcm_service.FCMService.is_available', return_value=True), \
         mock.patch('notifications.fcm_service.send_bus_arrival_notification', return_value={'success_count': 0}) as legacy:
        arrive(trip, rs)
    assert not NotificationEvent.all_objects.exists()
