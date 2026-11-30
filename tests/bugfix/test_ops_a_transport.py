"""Transport bugs: API-TRN-F03/F12/F18/F22/F24, API-DRV-F05/F08/F09 (+ the TripStopLog arrival signal)."""
from datetime import date, time
from decimal import Decimal
from unittest import mock

import pytest
from django.utils import timezone

from tests.bugfix.acad_helpers import make_year
from tests.bugfix.ops_a_helpers import restrict_plan
from tests.bugfix.ops_b_helpers import link_parent, make_student
from transport.models import (
    BusStop, Driver, EmergencyEvent, Route, RouteStop, StudentStopAssignment, Trip, TripStopLog, Vehicle,
)

pytestmark = pytest.mark.django_db


def _results(response):
    data = response.json()
    return data['results'] if isinstance(data, dict) and 'results' in data else data


class World:
    """One school's transport set-up."""

    def __init__(self, org, tag):
        self.org = org
        self.vehicle = Vehicle.all_objects.create(organization=org, vehicle_number=f'{tag}-BUS1', seating_capacity=40)
        self.stop = BusStop.all_objects.create(organization=org, name=f'{tag} stop', code=f'{tag}S1',
                                               latitude=Decimal('22.75'), longitude=Decimal('82.75'))
        self.driver = Driver.all_objects.create(
            organization=org, first_name='Dave', last_name=tag, phone=f'9{ord(tag[0])}00000000',
            email=f'dave-{tag}@example.com', role='driver', assigned_vehicle=self.vehicle)
        self.route = Route.all_objects.create(organization=org, name=f'{tag} route', code=f'{tag}R1',
                                              vehicle=self.vehicle, driver=self.driver)
        self.route_stop = RouteStop.objects.create(route=self.route, bus_stop=self.stop, sequence=1)
        self.trip = Trip.objects.create(route=self.route, date=date.today(), trip_type='pickup',
                                        driver=self.driver, vehicle=self.vehicle, status='scheduled')

    def start(self):
        self.trip.status = 'in_progress'
        self.trip.start_time = timezone.now()
        self.trip.current_latitude = Decimal('22.75')
        self.trip.current_longitude = Decimal('82.75')
        self.trip.save()
        return self.trip


@pytest.fixture
def wa(org_a):
    return World(org_a, 'A')


@pytest.fixture
def wb(org_b):
    return World(org_b, 'B')


def driver_client(make_client, world):
    """A driver-role user whose e-mail matches the Driver row (that is how the link works)."""
    c = make_client(world.org, 'driver')
    c.user.email = world.driver.email
    c.user.save()
    return c


# ----------------------------------------------------------------- API-TRN-F24 school isolation
def test_transport_lists_are_school_scoped(org_a, org_b, wa, wb, make_client):
    wa.start()
    wb.start()
    admin = make_client(org_a, 'school_admin')
    assert {v['vehicle_number'] for v in _results(admin.get('/transport/vehicles/'))} == {'A-BUS1'}
    assert {d['id'] for d in _results(admin.get('/transport/drivers/'))} == {str(wa.driver.id)}
    assert {r['code'] for r in _results(admin.get('/transport/routes/'))} == {'AR1'}
    assert {t['id'] for t in _results(admin.get('/transport/trips/'))} == {str(wa.trip.id)}
    assert [t['id'] for t in admin.get('/transport/trips/active_trips/').json()] == [str(wa.trip.id)]
    buses = admin.get('/transport/tracking/all_active_buses/').json()
    assert [b['trip_id'] for b in buses['active_buses']] == [str(wa.trip.id)]


def test_cannot_touch_another_schools_trip_or_rows(org_a, org_b, wa, wb, make_client):
    admin = make_client(org_a, 'school_admin')
    assert admin.post(f'/transport/trips/{wb.trip.id}/start_trip/', {}, format='json').status_code == 404
    assert admin.patch(f'/transport/vehicles/{wb.vehicle.id}/', {'status': 'retired'}, format='json').status_code == 404
    assert admin.get(f'/transport/trips/{wb.trip.id}/').status_code == 404
    # referencing another school's route when creating a trip is refused
    r = admin.post('/transport/trips/', {'route': str(wb.route.id), 'date': '2030-01-01', 'trip_type': 'drop'},
                   format='json')
    assert r.status_code == 400
    # a trip log pointing at another school's trip is refused too
    r = admin.post('/transport/trip-stop-logs/', {'trip': str(wb.trip.id), 'route_stop': str(wb.route_stop.id)},
                   format='json')
    assert r.status_code in (400, 404)
    assert TripStopLog.objects.count() == 0


def test_codes_are_per_school(org_a, org_b, wb, make_client):
    admin = make_client(org_a, 'school_admin')
    r = admin.post('/transport/vehicles/', {'vehicle_number': 'B-BUS1', 'seating_capacity': 30}, format='json')
    assert r.status_code == 201, r.content  # same number as school B's bus
    assert Vehicle.all_objects.get(pk=r.json()['id']).organization_id == org_a.id
    again = admin.post('/transport/vehicles/', {'vehicle_number': 'B-BUS1', 'seating_capacity': 30}, format='json')
    assert again.status_code == 400


def test_transport_needs_the_plan(org_a, wa, make_client):
    restrict_plan(org_a, hr=True)  # no 'transport'
    admin = make_client(org_a, 'school_admin')
    assert admin.get('/transport/vehicles/').status_code == 403
    assert admin.get('/transport/tracking/all_active_buses/').status_code == 403
    assert make_client(org_a, 'driver').get('/transport/driver/my_route/').status_code == 403


# ----------------------------------------------------------------- API-TRN-F03 PII
def test_drivers_and_assignments_not_visible_to_parents_and_students(org_a, wa, make_client):
    for role in ('parent', 'student'):
        c = make_client(org_a, role)
        assert c.get('/transport/drivers/').status_code == 403, role
        assert c.get(f'/transport/drivers/{wa.driver.id}/').status_code == 403, role
        assert c.get('/transport/vehicles/').status_code == 403, role
        assert c.post('/transport/vehicles/', {'vehicle_number': 'ZZ', 'seating_capacity': 5},
                      format='json').status_code == 403, role
    staff = make_client(org_a, 'school_staff')
    assert staff.get('/transport/drivers/').status_code == 200
    assert staff.post('/transport/drivers/', {'first_name': 'x', 'last_name': 'y', 'phone': '1'},
                      format='json').status_code == 403  # config is admin-only


def test_student_assignments_only_own_children_for_parents(org_a, wa, make_client):
    year = make_year(org_a, current=True)
    mine, theirs = make_student(org_a), make_student(org_a)
    for s in (mine, theirs):
        StudentStopAssignment.objects.create(student=s, academic_year=year, pickup_stop=wa.stop,
                                             pickup_route=wa.route)
    parent = make_client(org_a, 'parent')
    link_parent(parent, org_a, mine)
    ids = {a['student'] for a in _results(parent.get('/transport/student-assignments/'))}
    assert ids == {str(mine.id)}
    staff = make_client(org_a, 'school_staff')
    assert len(_results(staff.get('/transport/student-assignments/'))) == 2
    assert make_client(org_a, 'driver').get('/transport/student-assignments/').json()['results'] == []


# ----------------------------------------------------------------- API-TRN-F18 bus tracking IDOR
def test_bus_tracking_only_for_own_child(org_a, org_b, wa, make_client):
    year = make_year(org_a, current=True)
    mine, theirs = make_student(org_a), make_student(org_a)
    for s in (mine, theirs):
        StudentStopAssignment.objects.create(student=s, academic_year=year, pickup_stop=wa.stop,
                                             pickup_route=wa.route, drop_stop=wa.stop, drop_route=wa.route)
    wa.start()
    parent = make_client(org_a, 'parent')
    link_parent(parent, org_a, mine)
    url = '/transport/tracking/student_bus_location/?student_id='
    ok = parent.get(url + str(mine.id))
    assert ok.status_code == 200, ok.content
    forbidden = parent.get(url + str(theirs.id))
    assert forbidden.status_code == 403
    assert 'driver_phone' not in forbidden.content.decode()
    # an unrelated parent / a student / a driver cannot either
    assert make_client(org_a, 'parent').get(url + str(mine.id)).status_code == 403
    assert make_client(org_a, 'student').get(url + str(mine.id)).status_code == 403
    assert make_client(org_a, 'driver').get(url + str(mine.id)).status_code == 403
    # staff can look at any student of the school, but not of another school
    staff = make_client(org_a, 'school_staff')
    assert staff.get(url + str(theirs.id)).status_code == 200
    other = make_student(org_b)
    assert staff.get(url + str(other.id)).status_code == 404


# ----------------------------------------------------------------- API-TRN-F12 GPS range
@pytest.mark.parametrize('payload', [
    {'latitude': 999.0, 'longitude': 500},
    {'latitude': 91, 'longitude': 10},
    {'latitude': 10, 'longitude': -181},
])
def test_gps_out_of_range_is_rejected(org_a, wa, make_client, payload):
    admin = make_client(org_a, 'school_admin')
    r = admin.post(f'/transport/trips/{wa.trip.id}/start_trip/', payload, format='json')
    assert r.status_code == 400
    wa.trip.refresh_from_db()
    assert wa.trip.status == 'scheduled'
    wa.start()
    r = admin.post(f'/transport/trips/{wa.trip.id}/update_location/', payload, format='json')
    assert r.status_code == 400
    assert wa.trip.location_updates.count() == 0
    r = admin.post(f'/transport/trips/{wa.trip.id}/mark_stop_reached/',
                   {'route_stop_id': str(wa.route_stop.id), **payload}, format='json')
    assert r.status_code == 400


# ----------------------------------------------------------------- API-TRN-F22 emergencies
def test_emergency_resolve_is_guarded(org_a, org_b, wa, make_client):
    event = EmergencyEvent.all_objects.create(organization=org_a, trip=wa.trip, reported_by=wa.driver,
                                              event_type='breakdown')
    for role in ('student', 'parent'):
        assert make_client(org_a, role).post(f'/transport/emergencies/{event.id}/resolve/', {},
                                             format='json').status_code == 403
    assert make_client(org_a, 'driver').post(f'/transport/emergencies/{event.id}/resolve/', {},
                                             format='json').status_code == 403
    # another school's admin cannot see it
    assert make_client(org_b, 'school_admin').post(f'/transport/emergencies/{event.id}/resolve/', {},
                                                   format='json').status_code in (403, 404)
    staff = make_client(org_a, 'school_staff')
    ok = staff.post(f'/transport/emergencies/{event.id}/resolve/', {'resolution_notes': 'towed'}, format='json')
    assert ok.status_code == 200
    again = staff.post(f'/transport/emergencies/{event.id}/resolve/', {'resolution_notes': 'overwrite'},
                       format='json')
    assert again.status_code == 400
    event.refresh_from_db()
    assert event.status == 'resolved' and event.resolution_notes == 'towed'


def test_driver_reports_emergency_but_cannot_self_resolve(org_a, wa, make_client):
    drv = driver_client(make_client, wa)
    r = drv.post('/transport/emergencies/', {'event_type': 'accident', 'trip': str(wa.trip.id),
                                             'status': 'resolved', 'description': 'help'}, format='json')
    assert r.status_code == 201, r.content
    event = EmergencyEvent.all_objects.get(pk=r.json()['id'])
    assert event.status == 'reported'  # client-supplied status ignored
    assert event.reported_by_id == wa.driver.id and event.organization_id == org_a.id
    assert make_client(org_a, 'parent').post('/transport/emergencies/', {'event_type': 'other'},
                                             format='json').status_code == 403
    assert make_client(org_a, 'parent').get('/transport/emergencies/').status_code == 403


# ----------------------------------------------------------------- API-DRV-F09 drivers can operate trips
def test_driver_can_run_their_trip(org_a, wa, make_client):
    drv = driver_client(make_client, wa)
    r = drv.post(f'/transport/trips/{wa.trip.id}/start_trip/', {'latitude': 22.75, 'longitude': 82.75},
                 format='json')
    assert r.status_code == 200, r.content
    assert drv.post(f'/transport/trips/{wa.trip.id}/update_location/', {'latitude': 22.76, 'longitude': 82.76},
                    format='json').status_code == 200
    r = drv.post(f'/transport/trips/{wa.trip.id}/mark_stop_reached/', {'route_stop_id': str(wa.route_stop.id)},
                 format='json')
    assert r.status_code == 200
    assert drv.post(f'/transport/location-updates/', {'trip': str(wa.trip.id), 'latitude': '22.7', 'longitude': '82.7'},
                    format='json').status_code == 201
    assert drv.post(f'/transport/trips/{wa.trip.id}/end_trip/', {}, format='json').status_code == 200
    assert [t['id'] for t in drv.get('/transport/trips/my_trips/').json()] == [str(wa.trip.id)]
    assert drv.get('/transport/driver/my_route/').status_code == 200
    # drivers do not manage trips / config
    assert drv.post('/transport/trips/', {'route': str(wa.route.id), 'date': '2030-01-01', 'trip_type': 'drop'},
                    format='json').status_code == 403
    assert drv.get('/transport/vehicles/').status_code == 403


def test_driver_cannot_operate_someone_elses_trip(org_a, wa, make_client):
    other_driver = Driver.all_objects.create(organization=org_a, first_name='Eve', last_name='X', phone='1',
                                             email='eve@example.com', role='driver')
    trip2 = Trip.objects.create(route=wa.route, date=date.today(), trip_type='drop', driver=other_driver,
                                vehicle=wa.vehicle, status='in_progress')
    drv = driver_client(make_client, wa)
    assert drv.post(f'/transport/trips/{trip2.id}/update_location/', {'latitude': 1, 'longitude': 1},
                    format='json').status_code == 403
    assert drv.post(f'/transport/trips/{trip2.id}/end_trip/', {}, format='json').status_code == 403
    assert drv.post('/transport/location-updates/', {'trip': str(trip2.id), 'latitude': '1', 'longitude': '1'},
                    format='json').status_code == 403
    assert str(trip2.id) not in {t['id'] for t in _results(drv.get('/transport/trips/'))}


def test_a_blank_email_does_not_link_every_driver(org_a, wa, make_client):
    Driver.all_objects.filter(pk=wa.driver.pk).update(email='')
    c = make_client(org_a, 'driver')  # user with a (generated) e-mail, driver row has none
    c.user.email = ''
    c.user.save()
    assert c.get('/transport/driver/my_route/').status_code == 404


# ----------------------------------------------------------------- API-DRV-F05 / F08 portal
def test_route_students_only_driver_or_staff(org_a, org_b, wa, wb, make_client):
    url = f'/transport/driver/route_students/?route_id={wa.route.id}'
    assert make_client(org_a, 'parent').get(url).status_code == 403
    assert make_client(org_a, 'student').get(url).status_code == 403
    assert make_client(org_a, 'school_staff').get(url).status_code == 200
    assert driver_client(make_client, wa).get(url).status_code == 200
    stranger = Driver.all_objects.create(organization=org_a, first_name='S', last_name='T', phone='2',
                                         email='stranger@example.com', role='driver')
    c = make_client(org_a, 'driver')
    c.user.email = stranger.email
    c.user.save()
    assert c.get(url).status_code == 403  # not assigned to that route
    assert make_client(org_a, 'school_admin').get(
        f'/transport/driver/route_students/?route_id={wb.route.id}').status_code == 404


def test_driver_cannot_mark_boarding_on_another_drivers_trip(org_a, wa, make_client):
    student = make_student(org_a)
    other_driver = Driver.all_objects.create(organization=org_a, first_name='Eve', last_name='X', phone='1',
                                             email='eve@example.com', role='driver')
    trip2 = Trip.objects.create(route=wa.route, date=date.today(), trip_type='drop', driver=other_driver,
                                status='in_progress')
    drv = driver_client(make_client, wa)
    payload = {'student_id': str(student.id), 'route_stop_id': str(wa.route_stop.id),
               'boarding_status': 'boarded'}
    r = drv.post('/transport/driver/mark_boarding/', {**payload, 'trip_id': str(trip2.id)}, format='json')
    assert r.status_code == 403
    wa.start()
    r = drv.post('/transport/driver/mark_boarding/', {**payload, 'trip_id': str(wa.trip.id)}, format='json')
    assert r.status_code == 200, r.content
    # a student of another school cannot be boarded
    r = drv.post('/transport/driver/mark_boarding/', {**payload, 'trip_id': str(wa.trip.id),
                                                      'student_id': '00000000-0000-0000-0000-000000000000'},
                 format='json')
    assert r.status_code == 404


# ----------------------------------------------------------------- TripStopLog arrival signal
@pytest.fixture
def fcm():
    with mock.patch('notifications.fcm_service.FCMService.is_available', return_value=True), \
         mock.patch('notifications.fcm_service.send_bus_arrival_notification',
                    return_value={'success_count': 1}) as arrival, \
         mock.patch('notifications.fcm_service.send_bus_departure_notification',
                    return_value={'success_count': 1}) as departure:
        yield arrival, departure


def _parent_with_token(org, make_client, student, token='tok-1'):
    from notifications.models import DeviceToken
    parent = make_client(org, 'parent')
    link_parent(parent, org, student)
    DeviceToken.objects.create(user=parent.user, token=token, platform='android', is_active=True)
    return parent


def test_arrival_signal_notifies_parents_of_students_at_the_stop(org_a, wa, make_client, fcm):
    """API-TRN-U08: parents were never found (the signal queried a field that does not exist)."""
    arrival, departure = fcm
    year = make_year(org_a, current=True)
    student = make_student(org_a)
    StudentStopAssignment.objects.create(student=student, academic_year=year, pickup_stop=wa.stop,
                                         pickup_route=wa.route)
    _parent_with_token(org_a, make_client, student)
    wa.start()
    log = TripStopLog.objects.create(trip=wa.trip, route_stop=wa.route_stop, arrival_time=timezone.now())
    assert arrival.call_count == 1
    assert arrival.call_args.kwargs['parent_tokens'] == ['tok-1']
    # (b) updating the log without a departure time does not notify again
    log.passengers_boarded = 3
    log.save()
    assert arrival.call_count == 1 and departure.call_count == 0


def test_arrival_signal_ignores_other_schools_students_and_missing_fcm(org_a, org_b, wa, wb, make_client, fcm):
    arrival, departure = fcm
    year_b = make_year(org_b, current=True)
    sb = make_student(org_b)
    StudentStopAssignment.objects.create(student=sb, academic_year=year_b, pickup_stop=wb.stop,
                                         pickup_route=wb.route)
    _parent_with_token(org_b, make_client, sb, 'tok-b')
    make_year(org_a, current=True)  # school A has a current year but nobody at the stop
    wa.start()
    TripStopLog.objects.create(trip=wa.trip, route_stop=wa.route_stop, arrival_time=timezone.now())
    assert arrival.call_count == 0
    # (c) FCM unavailable: nothing is sent
    with mock.patch('notifications.fcm_service.FCMService.is_available', return_value=False):
        wb.start()
        TripStopLog.objects.create(trip=wb.trip, route_stop=wb.route_stop, arrival_time=timezone.now())
    assert arrival.call_count == 0


def test_second_mark_stop_reached_notifies_departure_once(org_a, wa, make_client, fcm):
    arrival, departure = fcm
    year = make_year(org_a, current=True)
    student = make_student(org_a)
    StudentStopAssignment.objects.create(student=student, academic_year=year, pickup_stop=wa.stop,
                                         pickup_route=wa.route)
    _parent_with_token(org_a, make_client, student)
    wa.start()
    drv = driver_client(make_client, wa)
    url = f'/transport/trips/{wa.trip.id}/mark_stop_reached/'
    body = {'route_stop_id': str(wa.route_stop.id)}
    assert drv.post(url, body, format='json').json()['notifications_triggered'] is True
    assert drv.post(url, body, format='json').status_code == 200
    first_departure = TripStopLog.objects.get().departure_time
    assert drv.post(url, body, format='json').status_code == 200  # a repeat must not re-notify
    assert arrival.call_count == 1 and departure.call_count == 1
    assert TripStopLog.objects.get().departure_time == first_departure


# ----------------------------------------------------------------- mobile follow-ups
def test_my_trips_and_my_route_match_driver_by_phone_too(org_a, wa, make_client):
    Driver.all_objects.filter(pk=wa.driver.pk).update(email='', phone='phone-only-drv')
    c = make_client(org_a, 'driver')
    c.user.username, c.user.email = 'phone-only-drv', ''
    c.user.save()
    assert [t['id'] for t in c.get('/transport/trips/my_trips/').json()] == [str(wa.trip.id)]
    assert c.get('/transport/driver/my_route/').status_code == 200


def test_my_trips_honours_date_param(org_a, wa, make_client):
    from datetime import timedelta
    tomorrow = date.today() + timedelta(days=1)
    t2 = Trip.objects.create(route=wa.route, date=tomorrow, trip_type='drop', driver=wa.driver)
    drv = driver_client(make_client, wa)
    assert [t['id'] for t in drv.get('/transport/trips/my_trips/').json()] == [str(wa.trip.id)]
    assert [t['id'] for t in drv.get(f'/transport/trips/my_trips/?date={tomorrow}').json()] == [str(t2.id)]
    assert drv.get('/transport/trips/my_trips/?date=nope').status_code == 400


def test_emergency_reporter_comes_from_the_authenticated_driver(org_a, wa, make_client):
    other = Driver.all_objects.create(organization=org_a, first_name='O', last_name='T', phone='7',
                                      email='o@example.com', role='driver')
    drv = driver_client(make_client, wa)
    r = drv.post('/transport/emergencies/', {'event_type': 'accident', 'trip': str(wa.trip.id),
                                             'reported_by': str(other.id)}, format='json')
    assert r.status_code == 201, r.content
    assert EmergencyEvent.all_objects.get(pk=r.json()['id']).reported_by_id == wa.driver.id
    # a helper (a Driver row with role helper) is resolved the same way
    helper = Driver.all_objects.create(organization=org_a, first_name='H', last_name='P', phone='8',
                                       email='helper@example.com', role='helper')
    hc = make_client(org_a, 'driver')
    hc.user.email = helper.email
    hc.user.save()
    r = hc.post('/transport/emergencies/', {'event_type': 'other', 'reported_by': str(wa.driver.id)}, format='json')
    assert r.status_code == 201, r.content
    assert EmergencyEvent.all_objects.get(pk=r.json()['id']).reported_by_id == helper.id
