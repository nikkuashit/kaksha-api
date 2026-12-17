"""pickup_delay: the worker tells guardians when the bus is late at their stop and has not arrived."""
from datetime import date, time

import pytest

from notifications.hub import clock, publishers
from notifications.models import NotificationEvent
from tests.notifications_hub.conftest import deliveries, sent, tick
from tests.notifications_hub.test_integrations import arrive, bus  # noqa: F401  (fixture)

pytestmark = pytest.mark.django_db
# the hub clock is Wed 16 Dec 2026, 10:00 IST (see conftest.NOW)


def set_due(trip, rs, hh, mm, kind='pickup'):
    trip.date = date(2026, 12, 16)
    trip.trip_type = kind
    trip.status = 'in_progress'
    trip.save()
    setattr(rs, 'pickup_time' if kind == 'pickup' else 'drop_time', time(hh, mm))
    rs.save()


def delay_events():
    return NotificationEvent.all_objects.filter(event_type='pickup_delay')


def test_a_late_bus_tells_the_guardian_once(bus):
    world, trip, rs = bus
    world.guardian()
    set_due(trip, rs, 9, 30)                       # due 09:30, now 10:00: 30 minutes late
    tick()
    assert delay_events().count() == 1
    ev = delay_events().get()
    assert ev.payload['stop'] == 'Gandhi Chowk' and ev.payload['minutes_late'] == 30
    tick(30)
    texts = [m['body'] for m in sent('whatsapp')]
    assert len(texts) == 1 and world.student.first_name in texts[0] and 'late' in texts[0].lower()
    tick(60)
    tick(60)
    assert delay_events().count() == 1             # later passes do not repeat it


def test_not_late_enough_stays_quiet(bus):
    world, trip, rs = bus
    world.guardian()
    set_due(trip, rs, 9, 55)                       # 5 minutes late, threshold is 10
    tick()
    assert not delay_events().exists()
    set_due(trip, rs, 10, 30)                      # not due yet
    tick(60)
    assert not delay_events().exists()


def test_a_bus_that_already_arrived_or_passed_the_stop_is_not_late(bus):
    world, trip, rs = bus
    world.guardian()
    set_due(trip, rs, 9, 30)
    arrive(trip, rs)                                # it did arrive (a bus_arriving event, not a delay)
    tick()
    assert not delay_events().exists()
    from transport.models import BusStop, RouteStop, TripStopLog
    later = RouteStop.objects.create(route=trip.route, bus_stop=BusStop.all_objects.create(
        organization=world.org, name='Later', code='LT1', latitude='22.8', longitude='82.8'), sequence=2,
        pickup_time=time(9, 30))
    earlier = RouteStop.objects.create(route=trip.route, bus_stop=BusStop.all_objects.create(
        organization=world.org, name='Earlier', code='ER1', latitude='22.6', longitude='82.6'), sequence=0,
        pickup_time=time(9, 0))
    TripStopLog.objects.filter(trip=trip).delete()
    TripStopLog.objects.create(trip=trip, route_stop=later, arrival_time=clock.now())
    tick(60)
    assert not delay_events().filter(payload__stop='Earlier').exists()   # the bus is already past it


def test_only_trips_in_progress_today_and_stale_ones_are_ignored(bus):
    world, trip, rs = bus
    world.guardian()
    set_due(trip, rs, 9, 30)
    trip.status = 'scheduled'
    trip.save()
    tick()
    assert not delay_events().exists()
    trip.status, trip.date = 'in_progress', date(2026, 12, 15)
    trip.save()
    tick(60)
    assert not delay_events().exists()             # yesterday's trip
    set_due(trip, rs, 6, 0)                        # four hours late: stale, not late
    tick(60)
    assert not delay_events().exists()


def test_drop_trips_use_the_drop_time(bus):
    world, trip, rs = bus
    from transport.models import StudentStopAssignment
    world.guardian()
    StudentStopAssignment.objects.filter(student=world.student).update(drop_stop=rs.bus_stop, drop_route=trip.route)
    set_due(trip, rs, 9, 20, kind='drop')
    tick()
    assert delay_events().count() == 1


def test_scan_never_raises_and_respects_the_hub_switch(bus, monkeypatch):
    world, trip, rs = bus
    world.guardian()
    set_due(trip, rs, 9, 30)
    monkeypatch.setattr(publishers, 'publish_pickup_delay', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('x')))
    assert publishers.scan_pickup_delays(clock.now()) == 0          # logged, not raised
    monkeypatch.undo()
    from notifications.models import HubSettings
    HubSettings.all_objects.filter(organization=world.org).update(enabled=False)
    tick()
    assert not delay_events().exists()
