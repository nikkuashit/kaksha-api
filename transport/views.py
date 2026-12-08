"""ViewSets for Transport App - Vehicles, Drivers, Routes, Bus Stops"""

from kaksha.private_files import sign_file_url
import logging

from tenants.mixins import (
    FeatureGatedViewSetMixin,
    TenantScopedViewSetMixin,
    scope_by_organization,
    require_organization,
)
from accounts.permissions import (
    IsSchoolAdmin,
    IsStaffOrAdmin,
    get_role,
    is_staff_or_admin,
    DRIVER,
    PARENT,
    STUDENT,
)
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from django.core.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from .permissions import IsAdminOrStaffOrReadOnly, IsDriverOrStaffOrAdmin
from django.utils import timezone
from django.db.models import Q
from datetime import date, timedelta
from math import radians, cos, sin, asin, sqrt

logger = logging.getLogger(__name__)


def calculate_distance(lat1, lon1, lat2, lon2):
    """
    Calculate the distance between two points on Earth using Haversine formula.
    Returns distance in kilometers.
    """
    # Convert decimal degrees to radians
    lat1, lon1, lat2, lon2 = map(radians, [float(lat1), float(lon1), float(lat2), float(lon2)])

    # Haversine formula
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = sin(dlat/2)**2 + cos(lat1) * cos(lat2) * sin(dlon/2)**2
    c = 2 * asin(sqrt(a))

    # Radius of Earth in kilometers
    r = 6371

    return c * r


def calculate_eta(current_lat, current_lon, destination_lat, destination_lon, average_speed_kmh=30):
    """
    Calculate estimated time of arrival.
    Returns ETA in minutes.
    """
    if not all([current_lat, current_lon, destination_lat, destination_lon]):
        return None

    distance = calculate_distance(current_lat, current_lon, destination_lat, destination_lon)

    if average_speed_kmh <= 0:
        average_speed_kmh = 30  # Default speed

    # Time in hours = distance / speed
    time_hours = distance / average_speed_kmh

    # Convert to minutes
    time_minutes = time_hours * 60

    return round(time_minutes, 1)
from .models import (
    AttendanceLocation,
    Vehicle,
    Driver,
    BusStop,
    Route,
    RouteStop,
    StudentStopAssignment,
    Trip,
    TripStopLog,
    StudentBoardingLog,
    BusLocationUpdate,
)
from .serializers import (
    AttendanceLocationSerializer, AttendanceLocationListSerializer,
    VehicleSerializer, VehicleListSerializer,
    DriverSerializer, DriverListSerializer,
    BusStopSerializer, BusStopListSerializer,
    RouteSerializer, RouteListSerializer, RouteStopSerializer,
    StudentStopAssignmentSerializer, StudentStopAssignmentListSerializer,
    TripSerializer, TripListSerializer,
    TripStopLogSerializer, StudentBoardingLogSerializer,
    BusLocationUpdateSerializer, ActiveTripSerializer,
    TripActionSerializer, StopReachedSerializer,
    EmergencyEventSerializer, EmergencyEventListSerializer,
    StudentBoardingSerializer, RouteStudentSerializer,
)


# =============================================================================
# ROLE / OWNERSHIP HELPERS
# =============================================================================

def get_driver_for_user(request):
    """
    The Driver row of the logged-in user in the request's school (matched by
    e-mail or by phone == username), or None. Never matches blank e-mails.
    """
    organization = getattr(request, 'organization', None)
    user = request.user
    if organization is None or not user.is_authenticated:
        return None
    query = Q(phone=user.username)
    if user.email:
        query |= Q(email__iexact=user.email)
    return Driver.all_objects.filter(
        organization=organization, is_active=True
    ).filter(query).first()


def assert_trip_access(request, trip):
    """Staff/admin may operate any trip of their school; a driver only their own."""
    if is_staff_or_admin(request.user):
        return
    if get_role(request.user) == DRIVER:
        driver = get_driver_for_user(request)
        if driver is not None and driver.id in (trip.driver_id, trip.helper_id):
            return
    raise PermissionDenied('You are not assigned to this trip.')


def parent_can_view_student(user, student):
    """A parent may see only their own linked children; a student only themselves."""
    from academics.models import StudentParent
    role = get_role(user)
    if role == PARENT:
        from academics.models_safety import parent_links_q
        return parent_links_q(user.profile).filter(student=student).exists()
    if role == STUDENT:
        return bool(student.user_profile_id and student.user_profile.user_id == user.id)
    return False


class ActionRolePermissionsMixin:
    """
    Role rules per viewset: `read_permission` for safe methods,
    `write_permission` otherwise, `action_permissions` for named actions.
    Builds on get_permissions() of the tenant/feature mixins (they append
    IsSameTenant and HasFeature), so listing this mixin FIRST keeps both.
    """
    read_permission = IsStaffOrAdmin
    write_permission = IsSchoolAdmin
    action_permissions = {}

    def get_permissions(self):
        permission = self.action_permissions.get(self.action)
        if permission is None:
            safe = self.request.method in ('GET', 'HEAD', 'OPTIONS')
            permission = self.read_permission if safe else self.write_permission
        self.permission_classes = [permission]
        return super().get_permissions()


def driver_scope(queryset, request, prefix=''):
    """Drivers only see rows of trips they drive or help on."""
    if get_role(request.user) != DRIVER:
        return queryset
    driver = get_driver_for_user(request)
    if driver is None:
        return queryset.none()
    return queryset.filter(
        Q(**{f'{prefix}driver': driver}) | Q(**{f'{prefix}helper': driver})
    )


class AttendanceLocationViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    """
    ViewSet for AttendanceLocation (geofence configuration)
    Admin/Staff only for all operations
    """
    queryset = AttendanceLocation.all_objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'description']
    ordering_fields = ['name', 'is_primary', 'created_at']
    ordering = ['-is_primary', 'name']

    def get_serializer_class(self):
        if self.action == 'list':
            return AttendanceLocationListSerializer
        return AttendanceLocationSerializer

    def get_queryset(self):
        """Filter by active status"""
        queryset = super().get_queryset()

        # Filter by is_active
        is_active = self.request.query_params.get('is_active', None)
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        # Filter by is_primary
        is_primary = self.request.query_params.get('is_primary', None)
        if is_primary is not None:
            queryset = queryset.filter(is_primary=is_primary.lower() == 'true')

        return queryset

    @action(detail=False, methods=['get'])
    def primary(self, request):
        """Get the primary attendance location.

        200 with the location, or 200 `{"configured": false, "detail": ...}` when the school has not
        set one (clients fall back to a default; a 404 would just spam every teacher's console).
        """
        queryset = self.get_queryset().filter(is_primary=True, is_active=True)
        location = queryset.first()
        if location:
            serializer = AttendanceLocationSerializer(location)
            return Response(serializer.data)
        return Response({'configured': False, 'detail': 'No primary location found'})


class VehicleViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    """
    ViewSet for Vehicle management
    Admin/Staff only for all operations
    """
    queryset = Vehicle.all_objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['vehicle_number', 'make', 'model']
    ordering_fields = ['vehicle_number', 'vehicle_type', 'status', 'created_at']
    ordering = ['vehicle_number']

    def get_serializer_class(self):
        if self.action == 'list':
            return VehicleListSerializer
        return VehicleSerializer

    def get_queryset(self):
        """Filter vehicles based on query parameters"""
        queryset = super().get_queryset()

        # Filter by vehicle_type
        vehicle_type = self.request.query_params.get('vehicle_type', None)
        if vehicle_type:
            queryset = queryset.filter(vehicle_type=vehicle_type)

        # Filter by status
        vehicle_status = self.request.query_params.get('status', None)
        if vehicle_status:
            queryset = queryset.filter(status=vehicle_status)

        # Filter by is_active
        is_active = self.request.query_params.get('is_active', None)
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset


class DriverViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    """
    ViewSet for Driver management
    Admin/Staff only for all operations
    """
    queryset = Driver.all_objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['first_name', 'last_name', 'phone', 'license_number']
    ordering_fields = ['first_name', 'last_name', 'role', 'created_at']
    ordering = ['first_name', 'last_name']

    def get_serializer_class(self):
        if self.action == 'list':
            return DriverListSerializer
        return DriverSerializer

    def get_queryset(self):
        """Filter drivers based on query parameters"""
        queryset = super().get_queryset()

        # Filter by role
        role = self.request.query_params.get('role', None)
        if role:
            queryset = queryset.filter(role=role)

        # Filter by is_active
        is_active = self.request.query_params.get('is_active', None)
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        # Filter by assigned_vehicle
        has_vehicle = self.request.query_params.get('has_vehicle', None)
        if has_vehicle is not None:
            if has_vehicle.lower() == 'true':
                queryset = queryset.filter(assigned_vehicle__isnull=False)
            else:
                queryset = queryset.filter(assigned_vehicle__isnull=True)

        return queryset


class BusStopViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    """
    ViewSet for BusStop (pickup/drop nodal points)
    Admin/Staff only for all operations
    """
    queryset = BusStop.all_objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'code', 'address', 'landmark']
    ordering_fields = ['name', 'code', 'stop_type', 'created_at']
    ordering = ['name']

    def get_serializer_class(self):
        if self.action == 'list':
            return BusStopListSerializer
        return BusStopSerializer

    def get_queryset(self):
        """Filter bus stops based on query parameters"""
        queryset = super().get_queryset()

        # Filter by stop_type
        stop_type = self.request.query_params.get('stop_type', None)
        if stop_type:
            queryset = queryset.filter(stop_type=stop_type)

        # Filter by is_active
        is_active = self.request.query_params.get('is_active', None)
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset


class RouteStopViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    tenant_lookup = 'route__organization'
    """
    ViewSet for RouteStop (route-stop junction)
    Admin/Staff only for all operations
    """
    queryset = RouteStop.objects.all()
    serializer_class = RouteStopSerializer
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['sequence', 'created_at']
    ordering = ['route', 'sequence']

    def get_queryset(self):
        """Filter route stops based on query parameters"""
        queryset = super().get_queryset()

        # Filter by route
        route = self.request.query_params.get('route', None)
        if route:
            queryset = queryset.filter(route_id=route)

        # Filter by bus_stop
        bus_stop = self.request.query_params.get('bus_stop', None)
        if bus_stop:
            queryset = queryset.filter(bus_stop_id=bus_stop)

        return queryset


class RouteViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    """
    ViewSet for Route management
    Admin/Staff only for all operations
    """
    queryset = Route.all_objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'code', 'description']
    ordering_fields = ['name', 'code', 'route_type', 'created_at']
    ordering = ['name']

    def get_serializer_class(self):
        if self.action == 'list':
            return RouteListSerializer
        return RouteSerializer

    def get_queryset(self):
        """Filter routes based on query parameters"""
        queryset = super().get_queryset().prefetch_related('route_stops', 'route_stops__bus_stop')

        # Filter by route_type
        route_type = self.request.query_params.get('route_type', None)
        if route_type:
            queryset = queryset.filter(route_type=route_type)

        # Filter by vehicle
        vehicle = self.request.query_params.get('vehicle', None)
        if vehicle:
            queryset = queryset.filter(vehicle_id=vehicle)

        # Filter by driver
        driver = self.request.query_params.get('driver', None)
        if driver:
            queryset = queryset.filter(driver_id=driver)

        # Filter by is_active
        is_active = self.request.query_params.get('is_active', None)
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset


class StudentStopAssignmentViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    tenant_lookup = 'student__organization'
    """
    ViewSet for StudentStopAssignment
    Admin/Staff only for all operations
    """
    queryset = StudentStopAssignment.objects.all()
    read_permission = IsAuthenticated  # parents/students are narrowed to their own children below
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['student__first_name', 'student__last_name', 'student__admission_number']
    ordering_fields = ['student__first_name', 'created_at']
    ordering = ['student__first_name']

    def get_serializer_class(self):
        if self.action == 'list':
            return StudentStopAssignmentListSerializer
        return StudentStopAssignmentSerializer

    def get_queryset(self):
        """Filter assignments based on query parameters"""
        queryset = super().get_queryset().select_related(
            'student', 'pickup_stop', 'pickup_route', 'drop_stop', 'drop_route', 'academic_year'
        )

        # Staff/admin see every assignment of the school; a parent only their
        # own children's, a student only their own; anyone else nothing.
        role = get_role(self.request.user)
        if role == PARENT:
            from academics.models_safety import parent_links_q
            queryset = queryset.filter(
                student_id__in=parent_links_q(self.request.user.profile).values('student_id'))
        elif role == STUDENT:
            queryset = queryset.filter(student__user_profile__user=self.request.user)
        elif not is_staff_or_admin(self.request.user):
            queryset = queryset.none()

        # Filter by student
        student = self.request.query_params.get('student', None)
        if student:
            queryset = queryset.filter(student_id=student)

        # Filter by pickup_stop
        pickup_stop = self.request.query_params.get('pickup_stop', None)
        if pickup_stop:
            queryset = queryset.filter(pickup_stop_id=pickup_stop)

        # Filter by pickup_route
        pickup_route = self.request.query_params.get('pickup_route', None)
        if pickup_route:
            queryset = queryset.filter(pickup_route_id=pickup_route)

        # Filter by academic_year
        academic_year = self.request.query_params.get('academic_year', None)
        if academic_year:
            queryset = queryset.filter(academic_year_id=academic_year)

        # Filter by is_active
        is_active = self.request.query_params.get('is_active', None)
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset


class TripViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    tenant_lookup = 'route__organization'
    """
    ViewSet for Trip tracking
    Admin/Staff only for all operations
    """
    queryset = Trip.objects.all()
    read_permission = IsDriverOrStaffOrAdmin  # drivers are narrowed to their own trips
    action_permissions = {
        'start_trip': IsDriverOrStaffOrAdmin,
        'end_trip': IsDriverOrStaffOrAdmin,
        'update_location': IsDriverOrStaffOrAdmin,
        'mark_stop_reached': IsDriverOrStaffOrAdmin,
        'arrive_at_stop': IsDriverOrStaffOrAdmin,
        'my_trips': IsDriverOrStaffOrAdmin,
        'active_trips': IsStaffOrAdmin,
    }
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['route__name', 'notes']
    ordering_fields = ['date', 'start_time', 'status', 'created_at']
    ordering = ['-date', '-start_time']

    def get_serializer_class(self):
        if self.action == 'list':
            return TripListSerializer
        return TripSerializer

    def get_queryset(self):
        """Filter trips based on query parameters"""
        queryset = super().get_queryset().select_related(
            'route', 'vehicle', 'driver', 'helper'
        ).prefetch_related('trip_stop_logs', 'student_boarding_logs')
        if self.action == 'list':
            queryset = driver_scope(queryset, self.request)

        # Filter by route
        route = self.request.query_params.get('route', None)
        if route:
            queryset = queryset.filter(route_id=route)

        # Filter by date
        date = self.request.query_params.get('date', None)
        if date:
            queryset = queryset.filter(date=date)

        # Filter by date range
        date_from = self.request.query_params.get('date_from', None)
        if date_from:
            queryset = queryset.filter(date__gte=date_from)

        date_to = self.request.query_params.get('date_to', None)
        if date_to:
            queryset = queryset.filter(date__lte=date_to)

        # Filter by trip_type
        trip_type = self.request.query_params.get('trip_type', None)
        if trip_type:
            queryset = queryset.filter(trip_type=trip_type)

        # Filter by status
        trip_status = self.request.query_params.get('status', None)
        if trip_status:
            queryset = queryset.filter(status=trip_status)

        # Filter by driver
        driver = self.request.query_params.get('driver', None)
        if driver:
            queryset = queryset.filter(driver_id=driver)

        # Filter by vehicle
        vehicle = self.request.query_params.get('vehicle', None)
        if vehicle:
            queryset = queryset.filter(vehicle_id=vehicle)

        return queryset

    def get_object(self):
        trip = super().get_object()
        # Drivers may only touch trips they drive/help on (403, not 404).
        assert_trip_access(self.request, trip)
        return trip

    @action(detail=True, methods=['post'])
    def start_trip(self, request, pk=None):
        """Driver action: Start a trip"""
        trip = self.get_object()

        if trip.status != 'scheduled':
            return Response(
                {'detail': f'Cannot start trip in {trip.status} status'},
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = TripActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        trip.status = 'in_progress'
        trip.start_time = timezone.now()

        if serializer.validated_data.get('odometer'):
            trip.start_odometer = serializer.validated_data['odometer']

        if serializer.validated_data.get('latitude') and serializer.validated_data.get('longitude'):
            trip.current_latitude = serializer.validated_data['latitude']
            trip.current_longitude = serializer.validated_data['longitude']
            trip.last_location_update = timezone.now()

            # Create initial location update
            BusLocationUpdate.objects.create(
                trip=trip,
                latitude=serializer.validated_data['latitude'],
                longitude=serializer.validated_data['longitude'],
                speed=serializer.validated_data.get('speed'),
                heading=serializer.validated_data.get('heading'),
                accuracy=serializer.validated_data.get('accuracy')
            )

        trip.save()

        return Response({
            'status': 'trip started',
            'trip': TripSerializer(trip).data
        })

    @action(detail=True, methods=['post'])
    def end_trip(self, request, pk=None):
        """Driver action: End a trip"""
        trip = self.get_object()

        if trip.status != 'in_progress':
            return Response(
                {'detail': f'Cannot end trip in {trip.status} status'},
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = TripActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        trip.status = 'completed'
        trip.end_time = timezone.now()

        if serializer.validated_data.get('odometer'):
            trip.end_odometer = serializer.validated_data['odometer']

        if serializer.validated_data.get('notes'):
            trip.notes = serializer.validated_data['notes']

        trip.save()

        return Response({
            'status': 'trip ended',
            'trip': TripSerializer(trip).data
        })

    @action(detail=True, methods=['post'])
    def update_location(self, request, pk=None):
        """Driver action: Update trip's current location"""
        trip = self.get_object()

        if trip.status != 'in_progress':
            return Response(
                {'detail': 'Can only update location for in-progress trips'},
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = TripActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        latitude = serializer.validated_data.get('latitude')
        longitude = serializer.validated_data.get('longitude')

        if latitude is None or longitude is None:
            return Response(
                {'detail': 'latitude and longitude are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Update trip's current location
        trip.current_latitude = latitude
        trip.current_longitude = longitude
        trip.last_location_update = timezone.now()
        trip.save(update_fields=['current_latitude', 'current_longitude', 'last_location_update'])

        # Create location update record
        location_update = BusLocationUpdate.objects.create(
            trip=trip,
            latitude=latitude,
            longitude=longitude,
            speed=serializer.validated_data.get('speed'),
            heading=serializer.validated_data.get('heading'),
            accuracy=serializer.validated_data.get('accuracy')
        )

        # FR104: Check geofence for upcoming stops and auto-create TripStopLog
        check_geofence_and_notify(trip, latitude, longitude)

        return Response({
            'status': 'location updated',
            'location': BusLocationUpdateSerializer(location_update).data
        })

    @action(detail=True, methods=['post'])
    def mark_stop_reached(self, request, pk=None):
        """
        Driver action: Mark that bus has reached a stop (FR104)

        This manually creates a TripStopLog which triggers parent notifications.
        POST /api/transport/trips/{trip_id}/mark_stop_reached/

        Body:
        {
            "route_stop_id": "uuid",
            "latitude": 22.1234,
            "longitude": 78.5678,
            "passengers_boarded": 5,
            "passengers_alighted": 0
        }
        """
        trip = self.get_object()

        if trip.status != 'in_progress':
            return Response(
                {'detail': 'Can only mark stops for in-progress trips'},
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = StopReachedSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        route_stop_id = serializer.validated_data['route_stop_id']

        # Verify route stop belongs to this trip's route
        try:
            route_stop = RouteStop.objects.get(id=route_stop_id, route=trip.route)
        except RouteStop.DoesNotExist:
            return Response(
                {'detail': 'Invalid route stop for this trip'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Create or update trip stop log
        trip_stop_log, created = TripStopLog.objects.get_or_create(
            trip=trip,
            route_stop=route_stop,
            defaults={
                'arrival_time': timezone.now(),
                'arrival_latitude': serializer.validated_data.get('latitude'),
                'arrival_longitude': serializer.validated_data.get('longitude'),
                'passengers_boarded': serializer.validated_data.get('passengers_boarded', 0),
                'passengers_alighted': serializer.validated_data.get('passengers_alighted', 0)
            }
        )

        if not created and trip_stop_log.departure_time is None:
            # Second call: mark departure (once - repeating the call must not
            # overwrite the time or re-notify parents)
            trip_stop_log.departure_time = timezone.now()
            trip_stop_log.save()

        # Signal will automatically trigger parent notifications
        return Response({
            'status': 'stop marked as reached',
            'stop_log': TripStopLogSerializer(trip_stop_log).data,
            'notifications_triggered': created  # True if this triggered arrival notifications
        })

    @action(detail=True, methods=['post'], url_path='arrive-stop')
    def arrive_at_stop(self, request, pk=None):
        """
        Manually trigger bus arrival at a stop (FR104)

        Alternative endpoint with simplified body.
        POST /api/transport/trips/{trip_id}/arrive-stop/

        Body:
        {
            "stop_id": "bus_stop_uuid"  # BusStop ID (not RouteStop)
        }
        """
        trip = self.get_object()

        if trip.status != 'in_progress':
            return Response(
                {'detail': 'Trip must be in progress'},
                status=status.HTTP_400_BAD_REQUEST
            )

        stop_id = request.data.get('stop_id')
        if not stop_id:
            return Response(
                {'detail': 'stop_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Find the RouteStop for this BusStop on this trip's route
        try:
            route_stop = RouteStop.objects.get(
                route=trip.route,
                bus_stop_id=stop_id
            )
        except RouteStop.DoesNotExist:
            return Response(
                {'detail': 'This stop is not on this route'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Check if already arrived
        existing_log = TripStopLog.objects.filter(
            trip=trip,
            route_stop=route_stop,
            arrival_time__isnull=False
        ).first()

        if existing_log:
            return Response({
                'status': 'already_arrived',
                'message': 'Bus has already arrived at this stop',
                'stop_log': TripStopLogSerializer(existing_log).data
            })

        # Create arrival log
        trip_stop_log = TripStopLog.objects.create(
            trip=trip,
            route_stop=route_stop,
            arrival_time=timezone.now(),
            arrival_latitude=trip.current_latitude,
            arrival_longitude=trip.current_longitude
        )

        # Signal will trigger parent notifications automatically
        return Response({
            'status': 'arrival_logged',
            'message': f'Bus arrival logged at {route_stop.bus_stop.name}',
            'stop_log': TripStopLogSerializer(trip_stop_log).data,
            'notifications_sent': True
        })

    @action(detail=False, methods=['get'])
    def active_trips(self, request):
        """Get all active (in-progress) trips"""
        today = date.today()
        active_trips = scope_by_organization(
            Trip.objects.all(), request, 'route__organization'
        ).filter(
            status='in_progress',
            date=today
        ).select_related('route', 'vehicle', 'driver', 'helper').prefetch_related(
            'location_updates', 'trip_stop_logs'
        )

        serializer = ActiveTripSerializer(active_trips, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def my_trips(self, request):
        """Get trips for the current driver"""
        user = request.user

        # Find driver record for this user
        driver = get_driver_for_user(request)
        if driver is None:
            return Response(
                {'detail': 'Driver profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Trips of the requested day (?date=YYYY-MM-DD), default today
        day = request.query_params.get('date')
        try:
            day = date.fromisoformat(day) if day else date.today()
        except ValueError:
            return Response({'detail': 'date must be YYYY-MM-DD'}, status=status.HTTP_400_BAD_REQUEST)
        trips = Trip.objects.filter(
            Q(driver=driver) | Q(helper=driver),
            date=day
        ).select_related('route', 'vehicle', 'driver', 'helper')

        serializer = TripSerializer(trips, many=True)
        return Response(serializer.data)


class TripStopLogViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    tenant_lookup = 'trip__route__organization'
    """
    ViewSet for TripStopLog
    Admin/Staff only for all operations
    """
    queryset = TripStopLog.objects.all()
    serializer_class = TripStopLogSerializer
    read_permission = IsDriverOrStaffOrAdmin
    write_permission = IsStaffOrAdmin
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['arrival_time', 'created_at']
    ordering = ['arrival_time']

    def get_queryset(self):
        """Filter trip stop logs based on query parameters"""
        queryset = super().get_queryset().select_related('trip', 'route_stop', 'route_stop__bus_stop')
        queryset = driver_scope(queryset, self.request, 'trip__')

        # Filter by trip
        trip = self.request.query_params.get('trip', None)
        if trip:
            queryset = queryset.filter(trip_id=trip)

        return queryset


class StudentBoardingLogViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    tenant_lookup = 'trip__route__organization'
    """
    ViewSet for StudentBoardingLog
    Admin/Staff only for all operations
    """
    queryset = StudentBoardingLog.objects.all()
    serializer_class = StudentBoardingLogSerializer
    read_permission = IsDriverOrStaffOrAdmin
    write_permission = IsStaffOrAdmin
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['student__first_name', 'student__last_name']
    ordering_fields = ['boarding_time', 'created_at']
    ordering = ['boarding_time']

    def get_queryset(self):
        """Filter student boarding logs based on query parameters"""
        queryset = super().get_queryset().select_related(
            'trip', 'student', 'boarding_stop', 'boarding_stop__bus_stop', 'marked_by'
        )
        queryset = driver_scope(queryset, self.request, 'trip__')

        # Filter by trip
        trip = self.request.query_params.get('trip', None)
        if trip:
            queryset = queryset.filter(trip_id=trip)

        # Filter by student
        student = self.request.query_params.get('student', None)
        if student:
            queryset = queryset.filter(student_id=student)

        # Filter by boarding_status
        boarding_status = self.request.query_params.get('boarding_status', None)
        if boarding_status:
            queryset = queryset.filter(boarding_status=boarding_status)

        return queryset


class BusLocationUpdateViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    tenant_lookup = 'trip__route__organization'
    """
    ViewSet for BusLocationUpdate
    Read-only for most users, create for drivers
    """
    queryset = BusLocationUpdate.objects.all()
    serializer_class = BusLocationUpdateSerializer
    read_permission = IsDriverOrStaffOrAdmin
    action_permissions = {'create': IsDriverOrStaffOrAdmin}
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['created_at']
    ordering = ['-created_at']

    def get_queryset(self):
        """Filter location updates based on query parameters"""
        queryset = super().get_queryset().select_related('trip', 'trip__route')
        queryset = driver_scope(queryset, self.request, 'trip__')

        # Filter by trip
        trip = self.request.query_params.get('trip', None)
        if trip:
            queryset = queryset.filter(trip_id=trip)

        # Filter by date range
        date_from = self.request.query_params.get('date_from', None)
        if date_from:
            queryset = queryset.filter(created_at__gte=date_from)

        date_to = self.request.query_params.get('date_to', None)
        if date_to:
            queryset = queryset.filter(created_at__lte=date_to)

        return queryset

    def perform_create(self, serializer):
        # A driver may only post positions for a trip they are assigned to.
        assert_trip_access(self.request, serializer.validated_data['trip'])
        super().perform_create(serializer)

    @action(detail=False, methods=['get'])
    def trip_trail(self, request):
        """Get location trail for a specific trip"""
        trip_id = request.query_params.get('trip_id')

        if not trip_id:
            return Response(
                {'detail': 'trip_id parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            trip = scope_by_organization(
                Trip.objects.all(), request, 'route__organization'
            ).get(id=trip_id)
        except (Trip.DoesNotExist, ValueError, ValidationError):
            return Response(
                {'detail': 'Trip not found'},
                status=status.HTTP_404_NOT_FOUND
            )
        assert_trip_access(request, trip)

        # Get all location updates for this trip
        updates = BusLocationUpdate.objects.filter(trip=trip).order_by('created_at')

        # Format as coordinate trail
        trail = [{
            'latitude': float(update.latitude),
            'longitude': float(update.longitude),
            'speed': float(update.speed) if update.speed else None,
            'heading': float(update.heading) if update.heading else None,
            'timestamp': update.created_at
        } for update in updates]

        return Response({
            'trip_id': str(trip.id),
            'route_name': trip.route.name,
            'trail': trail,
            'total_points': len(trail)
        })


class EmergencyEventViewSet(ActionRolePermissionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'transport'
    """
    ViewSet for Emergency Event logging
    Drivers can create emergency events, admins can manage them
    """
    queryset = None
    read_permission = IsDriverOrStaffOrAdmin
    action_permissions = {
        'create': IsDriverOrStaffOrAdmin,
        'acknowledge': IsStaffOrAdmin,
        'resolve': IsStaffOrAdmin,
    }
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['created_at', 'status', 'severity']
    ordering = ['-created_at']

    def get_queryset(self):
        from .models import EmergencyEvent
        queryset = scope_by_organization(
            EmergencyEvent.all_objects.all(), self.request
        ).select_related(
            'trip', 'trip__route', 'trip__vehicle', 'reported_by', 'acknowledged_by'
        )
        if get_role(self.request.user) == DRIVER:
            driver = get_driver_for_user(self.request)
            queryset = queryset.filter(reported_by=driver) if driver else queryset.none()

        # Filter by status
        event_status = self.request.query_params.get('status', None)
        if event_status:
            queryset = queryset.filter(status=event_status)

        # Filter by event type
        event_type = self.request.query_params.get('event_type', None)
        if event_type:
            queryset = queryset.filter(event_type=event_type)

        # Filter by date
        date_from = self.request.query_params.get('date_from', None)
        if date_from:
            queryset = queryset.filter(created_at__gte=date_from)

        return queryset

    def get_serializer_class(self):
        if self.action == 'list':
            return EmergencyEventListSerializer
        return EmergencyEventSerializer

    def perform_create(self, serializer):
        organization = require_organization(self.request)
        trip = serializer.validated_data.get('trip')
        extra = {
            # a new event always starts as 'reported'; the response workflow
            # (acknowledge / resolve) is staff-only
            'status': 'reported',
            'acknowledged_at': None,
            'acknowledged_by': None,
            'resolved_at': None,
            'resolution_notes': '',
        }
        if get_role(self.request.user) == DRIVER:
            driver = get_driver_for_user(self.request)
            if driver is None:
                raise PermissionDenied('No driver profile is linked to this account.')
            if trip is not None:
                assert_trip_access(self.request, trip)
            extra['reported_by'] = driver
        serializer.save(organization=organization, **extra)

    @action(detail=True, methods=['post'])
    def acknowledge(self, request, pk=None):
        """Acknowledge an emergency event"""
        from .models import EmergencyEvent
        event = self.get_object()

        if event.status != 'reported':
            return Response(
                {'detail': 'Event already acknowledged'},
                status=status.HTTP_400_BAD_REQUEST
            )

        event.status = 'acknowledged'
        event.acknowledged_at = timezone.now()
        event.acknowledged_by = request.user.profile if hasattr(request.user, 'profile') else None
        event.save()

        return Response({
            'status': 'acknowledged',
            'event': EmergencyEventSerializer(event).data
        })

    @action(detail=True, methods=['post'])
    def resolve(self, request, pk=None):
        """Resolve an emergency event"""
        from .models import EmergencyEvent
        event = self.get_object()

        if event.status in ('resolved', 'cancelled'):
            return Response(
                {'detail': f'Event is already {event.status}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        resolution_notes = request.data.get('resolution_notes', '')

        event.status = 'resolved'
        event.resolved_at = timezone.now()
        event.resolution_notes = resolution_notes
        event.save()

        return Response({
            'status': 'resolved',
            'event': EmergencyEventSerializer(event).data
        })


class DriverPortalViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ViewSet):
    required_feature = 'transport'
    """
    ViewSet for driver-specific operations
    Provides endpoints for driver mobile app
    """
    permission_classes = [IsDriverOrStaffOrAdmin]

    @action(detail=False, methods=['get'])
    def my_route(self, request):
        """Get driver's assigned route for today"""
        user = request.user

        # Find driver record for this user
        driver = get_driver_for_user(request)
        if driver is None:
            return Response(
                {'detail': 'Driver profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Get today's trip for this driver
        today = date.today()
        trip = Trip.objects.filter(
            Q(driver=driver) | Q(helper=driver),
            date=today,
            status__in=['scheduled', 'in_progress']
        ).select_related('route', 'vehicle', 'driver', 'helper').first()

        if not trip:
            return Response({
                'has_trip': False,
                'message': 'No active trip assigned for today'
            })

        serializer = TripSerializer(trip)
        return Response({
            'has_trip': True,
            'trip': serializer.data,
            'driver_role': 'driver' if trip.driver == driver else 'helper'
        })

    @action(detail=False, methods=['get'])
    def route_students(self, request):
        """Get all students assigned to a specific route with stops"""
        route_id = request.query_params.get('route_id')
        trip_id = request.query_params.get('trip_id')

        if not route_id:
            return Response(
                {'detail': 'route_id parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            route = scope_by_organization(Route.objects.all(), request).get(id=route_id)
        except (Route.DoesNotExist, ValueError, ValidationError):
            return Response(
                {'detail': 'Route not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # A driver only sees the students of a route they are assigned to.
        if get_role(request.user) == DRIVER:
            driver = get_driver_for_user(request)
            assigned = driver is not None and (
                route.driver_id == driver.id
                or route.helper_id == driver.id
                or Trip.objects.filter(route=route).filter(
                    Q(driver=driver) | Q(helper=driver)
                ).exists()
            )
            if not assigned:
                raise PermissionDenied('You are not assigned to this route.')

        # Get all stops in order
        route_stops = route.route_stops.all().order_by('sequence')

        # Get boarding logs if trip_id provided
        boarding_logs = {}
        if trip_id:
            try:
                trip = Trip.objects.get(id=trip_id, route=route)
                logs = StudentBoardingLog.objects.filter(trip=trip).select_related('student')
                boarding_logs = {log.student_id: log.boarding_status for log in logs}
            except (Trip.DoesNotExist, ValueError, ValidationError):
                pass

        # Build response with students grouped by stop
        from academics.models import Student, AcademicYear
        current_year = AcademicYear.all_objects.filter(
            organization_id=route.organization_id, is_current=True
        ).first()

        stops_data = []
        for route_stop in route_stops:
            # Get students assigned to this stop
            assignments = StudentStopAssignment.objects.filter(
                Q(pickup_stop=route_stop.bus_stop) | Q(drop_stop=route_stop.bus_stop),
                is_active=True,
                academic_year=current_year
            ).select_related('student', 'student__current_section', 'student__current_section__grade')

            students_data = []
            for assignment in assignments:
                student = assignment.student
                student_dict = {
                    'id': str(student.id),
                    'first_name': student.first_name,
                    'last_name': student.last_name,
                    'admission_number': student.admission_number,
                    'grade': student.current_section.grade.name if student.current_section else None,
                    'section': student.current_section.name if student.current_section else None,
                    'photo_url': sign_file_url(request, student.photo) if student.photo else None,
                    'boarding_status': boarding_logs.get(student.id, None)
                }
                students_data.append(student_dict)

            stops_data.append({
                'stop_id': str(route_stop.id),
                'stop_name': route_stop.bus_stop.name,
                'sequence': route_stop.sequence,
                'latitude': float(route_stop.bus_stop.latitude) if route_stop.bus_stop.latitude else None,
                'longitude': float(route_stop.bus_stop.longitude) if route_stop.bus_stop.longitude else None,
                'pickup_time': route_stop.pickup_time,
                'drop_time': route_stop.drop_time,
                'students': students_data,
                'students_count': len(students_data)
            })

        return Response({
            'route': {
                'id': str(route.id),
                'name': route.name,
                'code': route.code,
                'type': route.route_type
            },
            'stops': stops_data,
            'total_stops': len(stops_data),
            'total_students': sum(stop['students_count'] for stop in stops_data)
        })

    @action(detail=False, methods=['post'])
    def mark_boarding(self, request):
        """Mark student as boarded/alighted"""
        serializer = StudentBoardingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        trip_id = request.data.get('trip_id')
        if not trip_id:
            return Response(
                {'detail': 'trip_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            trip = scope_by_organization(
                Trip.objects.all(), request, 'route__organization'
            ).get(id=trip_id)
        except (Trip.DoesNotExist, ValueError, ValidationError):
            return Response(
                {'detail': 'Trip not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Find driver record for this user
        driver = get_driver_for_user(request)
        if driver is None:
            return Response(
                {'detail': 'Driver profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # The driver must be the one assigned to this trip (driver or helper).
        assert_trip_access(request, trip)

        # Create or update boarding log
        from academics.models import Student
        try:
            student = scope_by_organization(Student.objects.all(), request).get(
                id=serializer.validated_data['student_id']
            )
        except Student.DoesNotExist:
            return Response(
                {'detail': 'Student not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        try:
            route_stop = RouteStop.objects.get(
                id=serializer.validated_data['route_stop_id'], route=trip.route
            )
        except RouteStop.DoesNotExist:
            return Response(
                {'detail': 'Route stop not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        boarding_log, created = StudentBoardingLog.objects.update_or_create(
            trip=trip,
            student=student,
            defaults={
                'boarding_status': serializer.validated_data['boarding_status'],
                'boarding_stop': route_stop,
                'boarding_time': timezone.now(),
                'boarding_latitude': serializer.validated_data.get('latitude'),
                'boarding_longitude': serializer.validated_data.get('longitude'),
                'marked_by': driver,
                'notes': serializer.validated_data.get('notes', '')
            }
        )

        return Response({
            'status': 'success',
            'message': f"Student marked as {serializer.validated_data['boarding_status']}",
            'log': StudentBoardingLogSerializer(boarding_log).data
        })


class BusTrackingViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ViewSet):
    required_feature = 'transport'
    """
    Special ViewSet for bus tracking operations
    Provides real-time tracking data for parents and admins
    """
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['get'])
    def student_bus_location(self, request):
        """
        Get current bus location for a student's route.
        Parents can check their child's bus location.
        """
        student_id = request.query_params.get('student_id')

        if not student_id:
            return Response(
                {'detail': 'student_id parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get student's transport assignment (the student must be in this school)
        try:
            from academics.models import Student
            student = scope_by_organization(Student.objects.all(), request).get(id=student_id)
        except (Student.DoesNotExist, ValueError, ValidationError):
            return Response(
                {'detail': 'Student not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Staff/admin may look at any student of the school; a parent only at
        # their own children, a student only at themselves; nobody else.
        if not is_staff_or_admin(request.user) and not parent_can_view_student(request.user, student):
            raise PermissionDenied('You may only track the bus of your own child.')

        # Get active assignment
        today = date.today()
        assignment = StudentStopAssignment.objects.filter(
            student=student,
            is_active=True
        ).first()

        if not assignment:
            return Response(
                {'detail': 'No active transport assignment for this student'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Determine which route to check based on time of day
        from datetime import datetime
        current_time = datetime.now().time()
        is_morning = current_time.hour < 12

        route = assignment.pickup_route if is_morning else assignment.drop_route
        stop = assignment.pickup_stop if is_morning else assignment.drop_stop

        if not route:
            return Response(
                {'detail': f'No {"pickup" if is_morning else "drop"} route assigned'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Find active trip for this route today
        trip = Trip.objects.filter(
            route=route,
            date=today,
            status='in_progress'
        ).select_related('route', 'vehicle', 'driver').first()

        if not trip:
            return Response({
                'status': 'not_started',
                'message': 'Bus has not started yet',
                'route': route.name,
                'stop': stop.name if stop else None
            })

        # Calculate ETA to student's stop
        eta_minutes = None
        if trip.current_latitude and trip.current_longitude and stop and stop.latitude and stop.longitude:
            eta_minutes = calculate_eta(
                trip.current_latitude,
                trip.current_longitude,
                stop.latitude,
                stop.longitude
            )

        visited_ids = set(
            trip.trip_stop_logs.filter(arrival_time__isnull=False).values_list('route_stop_id', flat=True)
        )
        route_stops_payload = []
        current_assigned = False
        for rs in route.route_stops.select_related('bus_stop').order_by('sequence'):
            if rs.id in visited_ids:
                stop_status = 'completed'
            elif not current_assigned:
                stop_status = 'current'
                current_assigned = True
            else:
                stop_status = 'pending'
            route_stops_payload.append({
                'id': str(rs.id),
                'name': rs.bus_stop.name,
                'sequence': rs.sequence,
                'status': stop_status,
                'latitude': float(rs.bus_stop.latitude) if rs.bus_stop.latitude else None,
                'longitude': float(rs.bus_stop.longitude) if rs.bus_stop.longitude else None,
                'is_student_stop': bool(stop and rs.bus_stop_id == stop.id),
            })

        return Response({
            'status': 'in_progress',
            'route_stops': route_stops_payload,
            'trip': {
                'id': str(trip.id),
                'route_name': trip.route.name,
                'vehicle_number': trip.vehicle.vehicle_number if trip.vehicle else None,
                'driver_name': f"{trip.driver.first_name} {trip.driver.last_name}" if trip.driver else None,
                'driver_phone': trip.driver.phone if trip.driver else None,
                'start_time': trip.start_time,
            },
            'current_location': {
                'latitude': float(trip.current_latitude) if trip.current_latitude else None,
                'longitude': float(trip.current_longitude) if trip.current_longitude else None,
                'last_update': trip.last_location_update
            },
            'student_stop': {
                'name': stop.name if stop else None,
                'latitude': float(stop.latitude) if stop and stop.latitude else None,
                'longitude': float(stop.longitude) if stop and stop.longitude else None,
                'eta_minutes': eta_minutes
            }
        })

    @action(detail=False, methods=['get'], permission_classes=[IsStaffOrAdmin])
    def all_active_buses(self, request):
        """
        Get all active buses for admin dashboard.
        Shows real-time location of all in-progress trips.
        """
        today = date.today()
        active_trips = scope_by_organization(
            Trip.objects.all(), request, 'route__organization'
        ).filter(
            status='in_progress',
            date=today
        ).select_related('route', 'vehicle', 'driver', 'helper')

        buses = []
        for trip in active_trips:
            # Get next stops with ETA
            route_stops = trip.route.route_stops.all().order_by('sequence')
            visited_stops = trip.trip_stop_logs.filter(
                arrival_time__isnull=False
            ).values_list('route_stop_id', flat=True)

            next_stops = []
            for route_stop in route_stops:
                if route_stop.id not in visited_stops:
                    eta = None
                    if (trip.current_latitude and trip.current_longitude and
                        route_stop.bus_stop.latitude and route_stop.bus_stop.longitude):
                        eta = calculate_eta(
                            trip.current_latitude,
                            trip.current_longitude,
                            route_stop.bus_stop.latitude,
                            route_stop.bus_stop.longitude
                        )

                    next_stops.append({
                        'name': route_stop.bus_stop.name,
                        'sequence': route_stop.sequence,
                        'latitude': float(route_stop.bus_stop.latitude) if route_stop.bus_stop.latitude else None,
                        'longitude': float(route_stop.bus_stop.longitude) if route_stop.bus_stop.longitude else None,
                        'eta_minutes': eta
                    })
                    if len(next_stops) >= 3:
                        break

            buses.append({
                'trip_id': str(trip.id),
                'route_name': trip.route.name,
                'route_code': trip.route.code,
                'vehicle_number': trip.vehicle.vehicle_number if trip.vehicle else None,
                'driver_name': f"{trip.driver.first_name} {trip.driver.last_name}" if trip.driver else None,
                'driver_phone': trip.driver.phone if trip.driver else None,
                'trip_type': trip.trip_type,
                'start_time': trip.start_time,
                'current_location': {
                    'latitude': float(trip.current_latitude) if trip.current_latitude else None,
                    'longitude': float(trip.current_longitude) if trip.current_longitude else None,
                    'last_update': trip.last_location_update
                },
                'next_stops': next_stops
            })

        return Response({
            'active_buses': buses,
            'total_count': len(buses),
            'last_updated': timezone.now()
        })


# ==============================================================================
# GEOFENCE CHECKING FOR AUTO-NOTIFICATIONS (FR104)
# ==============================================================================

def check_geofence_and_notify(trip, current_lat, current_lon, geofence_radius_m=200):
    """
    Check if bus is within geofence of upcoming stops and auto-create arrival logs.

    Args:
        trip: Trip instance
        current_lat: Current latitude
        current_lon: Current longitude
        geofence_radius_m: Geofence radius in meters (default 200m)

    This function is called after each location update to automatically detect
    when a bus arrives at a stop without manual driver intervention.
    """
    try:
        # Get all stops for this route that haven't been visited yet
        visited_stop_ids = trip.trip_stop_logs.filter(
            arrival_time__isnull=False
        ).values_list('route_stop_id', flat=True)

        upcoming_stops = trip.route.route_stops.exclude(
            id__in=visited_stop_ids
        ).order_by('sequence')

        # Check next 2 stops only (for performance)
        for route_stop in upcoming_stops[:2]:
            bus_stop = route_stop.bus_stop

            # Skip if stop has no GPS coordinates
            if not bus_stop.latitude or not bus_stop.longitude:
                continue

            # Calculate distance to stop
            distance_km = calculate_distance(
                current_lat,
                current_lon,
                bus_stop.latitude,
                bus_stop.longitude
            )
            distance_m = distance_km * 1000

            # If within geofence, auto-create arrival log
            if distance_m <= geofence_radius_m:
                # Check if log already exists
                existing_log = TripStopLog.objects.filter(
                    trip=trip,
                    route_stop=route_stop
                ).first()

                if not existing_log:
                    # Auto-create arrival log
                    TripStopLog.objects.create(
                        trip=trip,
                        route_stop=route_stop,
                        arrival_time=timezone.now(),
                        arrival_latitude=current_lat,
                        arrival_longitude=current_lon,
                        passengers_boarded=0,  # Will be updated by driver
                        passengers_alighted=0
                    )
                    logger.info(
                        f"Auto-created arrival log for {bus_stop.name} "
                        f"(distance: {distance_m:.1f}m)"
                    )
                    # Signal will trigger parent notifications automatically
                    break  # Only process the closest stop

    except Exception as e:
        logger.error(f"Error in geofence checking: {e}", exc_info=True)
