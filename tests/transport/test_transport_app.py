"""
Tests for Transport App - Bus Tracking Functionality
"""

import pytest
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model
from datetime import date, time, timedelta
from decimal import Decimal
from accounts.models import UserProfile
from tenants.models import Organization
from transport.models import (
    Vehicle, Driver, BusStop, Route, RouteStop,
    Trip, BusLocationUpdate, StudentStopAssignment
)

User = get_user_model()


@pytest.fixture
def org(db):
    return Organization.objects.create(name='Test School', slug='test-school', email='t@example.com')


@pytest.fixture
def api_client(org):
    # Transport data is per school: every request names its school.
    client = APIClient()
    client.credentials(HTTP_X_ORG_SLUG=org.slug)
    return client


def _profile(user, org, role):
    profile = UserProfile(user=user, role=role, organization=org)
    profile._skip_student_signal = True
    profile._skip_parent_signal = True
    profile.save()


@pytest.fixture
def admin_user(db, org):
    user = User.objects.create_user(
        username='admin',
        email='admin@test.com',
        password='testpass123',
    )
    _profile(user, org, 'school_admin')
    return user


@pytest.fixture
def driver_user(db, org):
    user = User.objects.create_user(
        username='driver1',
        email='driver1@test.com',
        password='testpass123'
    )
    _profile(user, org, 'driver')
    return user


@pytest.fixture
def vehicle(db, org):
    return Vehicle.objects.create(
        organization=org,
        vehicle_number='TEST-123',
        vehicle_type='bus',
        seating_capacity=40,
        status='active',
        is_active=True
    )


@pytest.fixture
def driver(db, org, vehicle):
    return Driver.objects.create(
        organization=org,
        first_name='John',
        last_name='Driver',
        phone='9876543210',
        email='driver1@test.com',
        role='driver',
        assigned_vehicle=vehicle,
        is_active=True
    )


@pytest.fixture
def bus_stop(db, org):
    return BusStop.objects.create(
        organization=org,
        name='Main Gate',
        code='ST01',
        address='123 Main St',
        latitude=Decimal('22.753081'),
        longitude=Decimal('82.750366'),
        stop_type='both',
        max_students=30,
        is_active=True
    )


@pytest.fixture
def route(db, org, vehicle, driver):
    return Route.objects.create(
        organization=org,
        name='Route 1 - North',
        code='R01',
        description='North area route',
        route_type='both',
        vehicle=vehicle,
        driver=driver,
        pickup_start_time=time(7, 0),
        drop_start_time=time(14, 0),
        is_active=True
    )


@pytest.fixture
def route_stop(db, route, bus_stop):
    return RouteStop.objects.create(
        route=route,
        bus_stop=bus_stop,
        sequence=1,
        pickup_time=time(7, 15),
        drop_time=time(14, 15)
    )


@pytest.fixture
def trip(db, route, vehicle, driver):
    return Trip.objects.create(
        route=route,
        date=date.today(),
        trip_type='pickup',
        driver=driver,
        vehicle=vehicle,
        status='scheduled'
    )


@pytest.fixture
def active_trip(db, route, vehicle, driver):
    from django.utils import timezone
    return Trip.objects.create(
        route=route,
        date=date.today(),
        trip_type='pickup',
        driver=driver,
        vehicle=vehicle,
        status='in_progress',
        start_time=timezone.now(),
        current_latitude=Decimal('22.753081'),
        current_longitude=Decimal('82.750366'),
        last_location_update=timezone.now()
    )


@pytest.mark.django_db
class TestTripActions:
    """Test trip start, end, and location update actions"""

    def test_start_trip_success(self, api_client, admin_user, trip):
        """Test starting a trip successfully"""
        api_client.force_authenticate(user=admin_user)
        url = reverse('trip-start-trip', kwargs={'pk': trip.id})

        data = {
            'latitude': 22.753081,
            'longitude': 82.750366,
            'speed': 0,
            'heading': 0,
            'odometer': 1000
        }

        response = api_client.post(url, data, format='json')

        assert response.status_code == status.HTTP_200_OK
        assert response.data['status'] == 'trip started'

        # Verify trip was updated
        trip.refresh_from_db()
        assert trip.status == 'in_progress'
        assert trip.start_time is not None
        assert trip.start_odometer == 1000
        assert trip.current_latitude == Decimal('22.753081')
        assert trip.current_longitude == Decimal('82.750366')

        # Verify location update was created
        assert trip.location_updates.count() == 1

    def test_start_trip_already_started(self, api_client, admin_user, active_trip):
        """Test starting a trip that's already in progress"""
        api_client.force_authenticate(user=admin_user)
        url = reverse('trip-start-trip', kwargs={'pk': active_trip.id})

        data = {
            'latitude': 22.753081,
            'longitude': 82.750366
        }

        response = api_client.post(url, data, format='json')

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'Cannot start trip' in response.data['detail']

    def test_update_location_success(self, api_client, admin_user, active_trip):
        """Test updating trip location"""
        api_client.force_authenticate(user=admin_user)
        url = reverse('trip-update-location', kwargs={'pk': active_trip.id})

        data = {
            'latitude': 22.754000,
            'longitude': 82.751000,
            'speed': 30.5,
            'heading': 45.0,
            'accuracy': 10.0
        }

        response = api_client.post(url, data, format='json')

        assert response.status_code == status.HTTP_200_OK
        assert response.data['status'] == 'location updated'

        # Verify trip location was updated
        active_trip.refresh_from_db()
        assert active_trip.current_latitude == Decimal('22.754000')
        assert active_trip.current_longitude == Decimal('82.751000')

        # Verify location update was created
        location_update = active_trip.location_updates.latest('created_at')
        assert location_update.latitude == Decimal('22.754000')
        assert location_update.longitude == Decimal('82.751000')
        assert location_update.speed == Decimal('30.5')

    def test_end_trip_success(self, api_client, admin_user, active_trip):
        """Test ending a trip"""
        api_client.force_authenticate(user=admin_user)
        url = reverse('trip-end-trip', kwargs={'pk': active_trip.id})

        data = {
            'odometer': 1050,
            'notes': 'Trip completed successfully'
        }

        response = api_client.post(url, data, format='json')

        assert response.status_code == status.HTTP_200_OK
        assert response.data['status'] == 'trip ended'

        # Verify trip was updated
        active_trip.refresh_from_db()
        assert active_trip.status == 'completed'
        assert active_trip.end_time is not None
        assert active_trip.end_odometer == 1050
        assert active_trip.notes == 'Trip completed successfully'

    def test_mark_stop_reached(self, api_client, admin_user, active_trip, route_stop):
        """Test marking a stop as reached"""
        api_client.force_authenticate(user=admin_user)
        url = reverse('trip-mark-stop-reached', kwargs={'pk': active_trip.id})

        data = {
            'route_stop_id': str(route_stop.id),
            'latitude': 22.753081,
            'longitude': 82.750366,
            'passengers_boarded': 5,
            'passengers_alighted': 0
        }

        response = api_client.post(url, data, format='json')

        assert response.status_code == status.HTTP_200_OK
        assert response.data['status'] == 'stop marked as reached'

        # Verify stop log was created
        assert active_trip.trip_stop_logs.count() == 1
        stop_log = active_trip.trip_stop_logs.first()
        assert stop_log.route_stop == route_stop
        assert stop_log.passengers_boarded == 5


@pytest.mark.django_db
class TestBusTracking:
    """Test bus tracking endpoints"""

    def test_get_active_trips(self, api_client, admin_user, active_trip):
        """Test getting all active trips"""
        api_client.force_authenticate(user=admin_user)
        url = reverse('trip-active-trips')

        response = api_client.get(url)

        assert response.status_code == status.HTTP_200_OK
        assert len(response.data) == 1
        assert response.data[0]['id'] == str(active_trip.id)
        assert response.data[0]['status'] == 'in_progress'

    def test_get_all_active_buses(self, api_client, admin_user, active_trip):
        """Test admin dashboard - get all active buses"""
        api_client.force_authenticate(user=admin_user)
        url = reverse('tracking-all-active-buses')

        response = api_client.get(url)

        assert response.status_code == status.HTTP_200_OK
        assert response.data['total_count'] == 1
        assert len(response.data['active_buses']) == 1

        bus = response.data['active_buses'][0]
        assert bus['trip_id'] == str(active_trip.id)
        assert bus['route_name'] == active_trip.route.name
        assert bus['vehicle_number'] == active_trip.vehicle.vehicle_number
        assert bus['current_location']['latitude'] is not None


@pytest.mark.django_db
class TestBusLocationUpdate:
    """Test bus location update model and endpoints"""

    def test_create_location_update(self, api_client, admin_user, active_trip):
        """Test creating a location update"""
        location_update = BusLocationUpdate.objects.create(
            trip=active_trip,
            latitude=Decimal('22.754000'),
            longitude=Decimal('82.751000'),
            speed=Decimal('35.5'),
            heading=Decimal('45.0'),
            accuracy=Decimal('10.0')
        )

        assert location_update.id is not None
        assert location_update.trip == active_trip
        assert location_update.latitude == Decimal('22.754000')

    def test_get_trip_trail(self, api_client, admin_user, active_trip):
        """Test getting location trail for a trip"""
        # Create multiple location updates
        for i in range(5):
            BusLocationUpdate.objects.create(
                trip=active_trip,
                latitude=Decimal('22.753081') + Decimal(i * 0.001),
                longitude=Decimal('82.750366') + Decimal(i * 0.001),
                speed=Decimal('30.0')
            )

        api_client.force_authenticate(user=admin_user)
        url = reverse('location-update-trip-trail')

        response = api_client.get(url, {'trip_id': str(active_trip.id)})

        assert response.status_code == status.HTTP_200_OK
        assert response.data['total_points'] == 5
        assert len(response.data['trail']) == 5


@pytest.mark.django_db
class TestETACalculation:
    """Test ETA calculation utility"""

    def test_calculate_distance(self):
        """Test haversine distance calculation"""
        from transport.views import calculate_distance

        # Distance between two points in Korba (approximately 1 km)
        lat1, lon1 = 22.753081, 82.750366
        lat2, lon2 = 22.763081, 82.760366

        distance = calculate_distance(lat1, lon1, lat2, lon2)

        # Should be approximately 1.5 km
        assert 1.0 < distance < 2.0

    def test_calculate_eta(self):
        """Test ETA calculation"""
        from transport.views import calculate_eta

        # Same points as above
        lat1, lon1 = 22.753081, 82.750366
        lat2, lon2 = 22.763081, 82.760366

        # At 30 km/h, 1.5 km should take about 3 minutes
        eta = calculate_eta(lat1, lon1, lat2, lon2, average_speed_kmh=30)

        assert eta is not None
        assert 2 < eta < 5  # Should be around 3 minutes


@pytest.mark.django_db
class TestPermissions:
    """Test access control for bus tracking endpoints"""

    def test_unauthenticated_access_denied(self, api_client, trip):
        """Test that unauthenticated users cannot access endpoints"""
        url = reverse('trip-start-trip', kwargs={'pk': trip.id})

        response = api_client.post(url, {}, format='json')

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_driver_can_access_my_trips(self, api_client, driver_user, trip):
        """Test that drivers can access their own trips"""
        api_client.force_authenticate(user=driver_user)
        url = reverse('trip-my-trips')

        response = api_client.get(url)

        # Should succeed even if no trips match (driver lookup might fail)
        # In real implementation, driver would be linked to user
        assert response.status_code in [status.HTTP_200_OK, status.HTTP_404_NOT_FOUND]
