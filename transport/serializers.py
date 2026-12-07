"""
Serializers for Transport App - Vehicles, Drivers, Routes, Bus Stops
"""

from kaksha.private_files import sign_file_url
from rest_framework import serializers

from hr.serializers import OrgUniqueMixin
from tenants.mixins import ensure_same_organization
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
    EmergencyEvent,
)


class SameOrgChildMixin:
    """
    Child rows (trip logs, boarding logs, location updates, emergencies) have
    no school column of their own, and their parents come from managers that
    are not school-filtered. `org_checks` lists (field, path-to-organization_id)
    pairs; every referenced row must belong to the caller's school.
    """
    org_checks = ()

    def validate(self, attrs):
        attrs = super().validate(attrs)
        request = self.context.get('request')
        if request is not None:
            for field, attr in self.org_checks:
                ensure_same_organization(request, attrs.get(field), attr=attr)
        return attrs


# =============================================================================
# ATTENDANCE LOCATION (GEOFENCE) SERIALIZERS
# =============================================================================

class AttendanceLocationSerializer(serializers.ModelSerializer):
    """Serializer for AttendanceLocation (geofence) model"""

    class Meta:
        model = AttendanceLocation
        fields = [
            'id', 'name', 'description',
            'latitude', 'longitude', 'radius_meters',
            'is_primary', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class AttendanceLocationListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing attendance locations"""

    class Meta:
        model = AttendanceLocation
        fields = [
            'id', 'name', 'latitude', 'longitude', 'radius_meters',
            'is_primary', 'is_active'
        ]


# =============================================================================
# VEHICLE SERIALIZERS
# =============================================================================

class VehicleSerializer(OrgUniqueMixin, serializers.ModelSerializer):
    """Serializer for Vehicle model"""
    org_unique = (('vehicle_number',),)

    class Meta:
        model = Vehicle
        fields = [
            'id', 'vehicle_number', 'vehicle_type',
            'make', 'model', 'year_of_manufacture', 'seating_capacity',
            'registration_expiry', 'insurance_expiry', 'fitness_expiry', 'pollution_expiry',
            'is_gps_enabled', 'gps_device_id', 'status', 'is_active', 'notes',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class VehicleListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing vehicles"""

    class Meta:
        model = Vehicle
        fields = [
            'id', 'vehicle_number', 'vehicle_type', 'make', 'model',
            'seating_capacity', 'status', 'is_active'
        ]


# =============================================================================
# DRIVER SERIALIZERS
# =============================================================================

class DriverSerializer(serializers.ModelSerializer):
    """Serializer for Driver model"""
    full_name = serializers.SerializerMethodField()
    assigned_vehicle_number = serializers.CharField(
        source='assigned_vehicle.vehicle_number', read_only=True
    )

    class Meta:
        model = Driver
        fields = [
            'id', 'first_name', 'last_name', 'full_name',
            'phone', 'email', 'address', 'role', 'license_number', 'license_expiry',
            'assigned_vehicle', 'assigned_vehicle_number',
            'emergency_contact_name', 'emergency_contact_phone',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}"


class DriverListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing drivers"""
    full_name = serializers.SerializerMethodField()
    assigned_vehicle_number = serializers.CharField(
        source='assigned_vehicle.vehicle_number', read_only=True
    )

    class Meta:
        model = Driver
        fields = [
            'id', 'first_name', 'last_name', 'full_name', 'phone', 'role',
            'assigned_vehicle', 'assigned_vehicle_number', 'is_active'
        ]

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}"


# =============================================================================
# BUS STOP SERIALIZERS
# =============================================================================

class BusStopSerializer(OrgUniqueMixin, serializers.ModelSerializer):
    """Serializer for BusStop model"""
    org_unique = (('code',),)

    class Meta:
        model = BusStop
        fields = [
            'id', 'name', 'code', 'address', 'landmark',
            'latitude', 'longitude', 'stop_type', 'max_students',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class BusStopListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing bus stops"""

    class Meta:
        model = BusStop
        fields = [
            'id', 'name', 'code', 'stop_type', 'latitude', 'longitude',
            'max_students', 'is_active'
        ]


# =============================================================================
# ROUTE SERIALIZERS
# =============================================================================

class RouteStopSerializer(serializers.ModelSerializer):
    """Serializer for RouteStop junction table"""
    bus_stop_name = serializers.CharField(source='bus_stop.name', read_only=True)
    bus_stop_code = serializers.CharField(source='bus_stop.code', read_only=True)
    bus_stop_latitude = serializers.DecimalField(
        source='bus_stop.latitude', max_digits=10, decimal_places=7, read_only=True
    )
    bus_stop_longitude = serializers.DecimalField(
        source='bus_stop.longitude', max_digits=10, decimal_places=7, read_only=True
    )

    class Meta:
        model = RouteStop
        fields = [
            'id', 'route', 'bus_stop', 'bus_stop_name', 'bus_stop_code',
            'bus_stop_latitude', 'bus_stop_longitude',
            'sequence', 'pickup_time', 'drop_time', 'distance_from_previous',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class RouteSerializer(OrgUniqueMixin, serializers.ModelSerializer):
    """Serializer for Route model"""
    org_unique = (('code',),)
    vehicle_number = serializers.CharField(source='vehicle.vehicle_number', read_only=True)
    driver_name = serializers.SerializerMethodField()
    helper_name = serializers.SerializerMethodField()
    stops = RouteStopSerializer(source='route_stops', many=True, read_only=True)
    stop_count = serializers.SerializerMethodField()

    class Meta:
        model = Route
        fields = [
            'id', 'name', 'code', 'description',
            'route_type', 'vehicle', 'vehicle_number',
            'driver', 'driver_name', 'helper', 'helper_name',
            'pickup_start_time', 'drop_start_time',
            'stops', 'stop_count',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_driver_name(self, obj):
        if obj.driver:
            return f"{obj.driver.first_name} {obj.driver.last_name}"
        return None

    def get_helper_name(self, obj):
        if obj.helper:
            return f"{obj.helper.first_name} {obj.helper.last_name}"
        return None

    def get_stop_count(self, obj):
        return obj.route_stops.count()


class RouteListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing routes"""
    vehicle_number = serializers.CharField(source='vehicle.vehicle_number', read_only=True)
    driver_name = serializers.SerializerMethodField()
    stop_count = serializers.SerializerMethodField()

    class Meta:
        model = Route
        fields = [
            'id', 'name', 'code', 'route_type', 'vehicle', 'vehicle_number',
            'driver', 'driver_name', 'pickup_start_time', 'drop_start_time',
            'stop_count', 'is_active'
        ]

    def get_driver_name(self, obj):
        if obj.driver:
            return f"{obj.driver.first_name} {obj.driver.last_name}"
        return None

    def get_stop_count(self, obj):
        return obj.route_stops.count()


# =============================================================================
# STUDENT STOP ASSIGNMENT SERIALIZERS
# =============================================================================

class StudentStopAssignmentSerializer(serializers.ModelSerializer):
    """Serializer for StudentStopAssignment model"""
    student_name = serializers.SerializerMethodField()
    student_admission_number = serializers.CharField(
        source='student.admission_number', read_only=True
    )
    pickup_stop_name = serializers.CharField(source='pickup_stop.name', read_only=True)
    pickup_route_name = serializers.CharField(source='pickup_route.name', read_only=True)
    drop_stop_name = serializers.CharField(source='drop_stop.name', read_only=True)
    drop_route_name = serializers.CharField(source='drop_route.name', read_only=True)
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)

    class Meta:
        model = StudentStopAssignment
        fields = [
            'id', 'student', 'student_name', 'student_admission_number',
            'pickup_stop', 'pickup_stop_name', 'pickup_route', 'pickup_route_name',
            'drop_stop', 'drop_stop_name', 'drop_route', 'drop_route_name',
            'academic_year', 'academic_year_name',
            'is_active', 'notes', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"


class StudentStopAssignmentListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing student stop assignments"""
    student_name = serializers.SerializerMethodField()
    pickup_stop_name = serializers.CharField(source='pickup_stop.name', read_only=True)
    drop_stop_name = serializers.CharField(source='drop_stop.name', read_only=True)

    class Meta:
        model = StudentStopAssignment
        fields = [
            'id', 'student', 'student_name',
            'pickup_stop', 'pickup_stop_name',
            'drop_stop', 'drop_stop_name',
            'is_active'
        ]

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"


# =============================================================================
# TRIP SERIALIZERS
# =============================================================================

class TripStopLogSerializer(SameOrgChildMixin, serializers.ModelSerializer):
    """Serializer for TripStopLog"""
    org_checks = (('trip', 'route.organization_id'), ('route_stop', 'route.organization_id'))
    stop_name = serializers.CharField(source='route_stop.bus_stop.name', read_only=True)
    stop_sequence = serializers.IntegerField(source='route_stop.sequence', read_only=True)

    class Meta:
        model = TripStopLog
        fields = [
            'id', 'trip', 'route_stop', 'stop_name', 'stop_sequence',
            'arrival_time', 'departure_time',
            'arrival_latitude', 'arrival_longitude',
            'passengers_boarded', 'passengers_alighted',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class StudentBoardingLogSerializer(SameOrgChildMixin, serializers.ModelSerializer):
    """Serializer for StudentBoardingLog"""
    org_checks = (('trip', 'route.organization_id'), ('boarding_stop', 'route.organization_id'))
    student_name = serializers.SerializerMethodField()
    stop_name = serializers.CharField(source='boarding_stop.bus_stop.name', read_only=True)

    class Meta:
        model = StudentBoardingLog
        fields = [
            'id', 'trip', 'student', 'student_name',
            'boarding_status', 'boarding_stop', 'stop_name',
            'boarding_time', 'boarding_latitude', 'boarding_longitude',
            'marked_by', 'notes', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"


class TripSerializer(serializers.ModelSerializer):
    """Serializer for Trip model"""
    route_name = serializers.CharField(source='route.name', read_only=True)
    vehicle_number = serializers.CharField(source='vehicle.vehicle_number', read_only=True)
    driver_name = serializers.SerializerMethodField()
    helper_name = serializers.SerializerMethodField()
    stop_logs = TripStopLogSerializer(source='trip_stop_logs', many=True, read_only=True)
    boarding_logs = StudentBoardingLogSerializer(source='student_boarding_logs', many=True, read_only=True)

    class Meta:
        model = Trip
        fields = [
            'id', 'route', 'route_name', 'date', 'trip_type',
            'driver', 'driver_name', 'helper', 'helper_name',
            'vehicle', 'vehicle_number',
            'status', 'start_time', 'end_time',
            'start_odometer', 'end_odometer',
            'current_latitude', 'current_longitude', 'last_location_update',
            'notes', 'stop_logs', 'boarding_logs',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_driver_name(self, obj):
        if obj.driver:
            return f"{obj.driver.first_name} {obj.driver.last_name}"
        return None

    def get_helper_name(self, obj):
        if obj.helper:
            return f"{obj.helper.first_name} {obj.helper.last_name}"
        return None


class TripListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing trips"""
    route_name = serializers.CharField(source='route.name', read_only=True)
    vehicle_number = serializers.CharField(source='vehicle.vehicle_number', read_only=True)
    driver_name = serializers.SerializerMethodField()

    class Meta:
        model = Trip
        fields = [
            'id', 'route', 'route_name', 'date', 'trip_type',
            'driver', 'driver_name', 'vehicle', 'vehicle_number',
            'status', 'start_time', 'end_time'
        ]

    def get_driver_name(self, obj):
        if obj.driver:
            return f"{obj.driver.first_name} {obj.driver.last_name}"
        return None


# =============================================================================
# BUS LOCATION TRACKING SERIALIZERS
# =============================================================================

class BusLocationUpdateSerializer(SameOrgChildMixin, serializers.ModelSerializer):
    """Serializer for BusLocationUpdate model"""
    org_checks = (('trip', 'route.organization_id'),)

    class Meta:
        model = BusLocationUpdate
        fields = [
            'id', 'trip', 'latitude', 'longitude',
            'speed', 'heading', 'accuracy',
            'created_at'
        ]
        read_only_fields = ['id', 'created_at']


class ActiveTripSerializer(serializers.ModelSerializer):
    """Serializer for active trips with real-time tracking data"""
    route_name = serializers.CharField(source='route.name', read_only=True)
    route_code = serializers.CharField(source='route.code', read_only=True)
    vehicle_number = serializers.CharField(source='vehicle.vehicle_number', read_only=True)
    driver_name = serializers.SerializerMethodField()
    driver_phone = serializers.CharField(source='driver.phone', read_only=True)
    latest_location = serializers.SerializerMethodField()
    next_stops = serializers.SerializerMethodField()

    class Meta:
        model = Trip
        fields = [
            'id', 'route', 'route_name', 'route_code',
            'date', 'trip_type', 'status',
            'vehicle', 'vehicle_number',
            'driver', 'driver_name', 'driver_phone',
            'start_time', 'end_time',
            'current_latitude', 'current_longitude', 'last_location_update',
            'latest_location', 'next_stops'
        ]

    def get_driver_name(self, obj):
        if obj.driver:
            return f"{obj.driver.first_name} {obj.driver.last_name}"
        return None

    def get_latest_location(self, obj):
        """Get the most recent location update"""
        latest = obj.location_updates.order_by('-created_at').first()
        if latest:
            return {
                'latitude': float(latest.latitude),
                'longitude': float(latest.longitude),
                'speed': float(latest.speed) if latest.speed else None,
                'heading': float(latest.heading) if latest.heading else None,
                'timestamp': latest.created_at
            }
        elif obj.current_latitude and obj.current_longitude:
            return {
                'latitude': float(obj.current_latitude),
                'longitude': float(obj.current_longitude),
                'speed': None,
                'heading': None,
                'timestamp': obj.last_location_update
            }
        return None

    def get_next_stops(self, obj):
        """Get upcoming stops that haven't been reached yet"""
        # Get all route stops
        route_stops = obj.route.route_stops.all().order_by('sequence')

        # Get stops already visited
        visited_stops = obj.trip_stop_logs.filter(
            arrival_time__isnull=False
        ).values_list('route_stop_id', flat=True)

        # Return next 3 unvisited stops
        next_stops = []
        for route_stop in route_stops:
            if route_stop.id not in visited_stops:
                next_stops.append({
                    'id': str(route_stop.id),
                    'name': route_stop.bus_stop.name,
                    'sequence': route_stop.sequence,
                    'latitude': float(route_stop.bus_stop.latitude) if route_stop.bus_stop.latitude else None,
                    'longitude': float(route_stop.bus_stop.longitude) if route_stop.bus_stop.longitude else None,
                    'pickup_time': route_stop.pickup_time,
                    'drop_time': route_stop.drop_time
                })
                if len(next_stops) >= 3:
                    break

        return next_stops


class TripActionSerializer(serializers.Serializer):
    """Serializer for trip actions (start, end, update location)"""
    latitude = serializers.DecimalField(
        max_digits=10,
        decimal_places=7,
        min_value=-90,
        max_value=90,
        required=False,
        allow_null=True
    )
    longitude = serializers.DecimalField(
        max_digits=10,
        decimal_places=7,
        min_value=-180,
        max_value=180,
        required=False,
        allow_null=True
    )
    speed = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        required=False,
        allow_null=True
    )
    heading = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=0,
        max_value=360,
        required=False,
        allow_null=True
    )
    accuracy = serializers.DecimalField(
        max_digits=6,
        decimal_places=2,
        min_value=0,
        required=False,
        allow_null=True
    )
    odometer = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    notes = serializers.CharField(required=False, allow_blank=True)


class StopReachedSerializer(serializers.Serializer):
    """Serializer for marking a stop as reached"""
    route_stop_id = serializers.UUIDField(required=True)
    latitude = serializers.DecimalField(
        max_digits=10,
        decimal_places=7,
        min_value=-90,
        max_value=90,
        required=False,
        allow_null=True
    )
    longitude = serializers.DecimalField(
        max_digits=10,
        decimal_places=7,
        min_value=-180,
        max_value=180,
        required=False,
        allow_null=True
    )
    passengers_boarded = serializers.IntegerField(required=False, default=0, min_value=0)
    passengers_alighted = serializers.IntegerField(required=False, default=0, min_value=0)


# =============================================================================
# EMERGENCY EVENT SERIALIZERS
# =============================================================================

class EmergencyEventSerializer(SameOrgChildMixin, serializers.ModelSerializer):
    """Serializer for Emergency Event logging"""
    from .models import EmergencyEvent
    org_checks = (('trip', 'route.organization_id'),)

    reported_by_name = serializers.SerializerMethodField()
    acknowledged_by_name = serializers.SerializerMethodField()
    trip_info = serializers.SerializerMethodField()

    class Meta:
        model = EmergencyEvent
        fields = [
            'id', 'event_type', 'status', 'severity',
            'trip', 'trip_info',
            'reported_by', 'reported_by_name',
            'latitude', 'longitude',
            'description',
            'acknowledged_at', 'acknowledged_by', 'acknowledged_by_name',
            'resolved_at', 'resolution_notes',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_reported_by_name(self, obj):
        if obj.reported_by:
            return f"{obj.reported_by.first_name} {obj.reported_by.last_name}"
        return None

    def get_acknowledged_by_name(self, obj):
        if obj.acknowledged_by:
            return obj.acknowledged_by.get_full_name()
        return None

    def get_trip_info(self, obj):
        if obj.trip:
            return {
                'id': str(obj.trip.id),
                'route_name': obj.trip.route.name,
                'vehicle_number': obj.trip.vehicle.vehicle_number if obj.trip.vehicle else None,
                'trip_type': obj.trip.trip_type,
                'date': obj.trip.date
            }
        return None


class EmergencyEventListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing emergency events"""
    from .models import EmergencyEvent

    reported_by_name = serializers.SerializerMethodField()

    class Meta:
        model = EmergencyEvent
        fields = [
            'id', 'event_type', 'status', 'severity',
            'reported_by', 'reported_by_name',
            'description',
            'created_at'
        ]

    def get_reported_by_name(self, obj):
        if obj.reported_by:
            return f"{obj.reported_by.first_name} {obj.reported_by.last_name}"
        return None


# =============================================================================
# DRIVER-SPECIFIC SERIALIZERS
# =============================================================================

class StudentBoardingSerializer(serializers.Serializer):
    """Serializer for marking student boarding/alighting"""
    student_id = serializers.UUIDField(required=True)
    route_stop_id = serializers.UUIDField(required=True)
    boarding_status = serializers.ChoiceField(
        choices=['boarded', 'alighted', 'absent', 'not_applicable'],
        required=True
    )
    latitude = serializers.DecimalField(
        max_digits=10,
        decimal_places=7,
        min_value=-90,
        max_value=90,
        required=False,
        allow_null=True
    )
    longitude = serializers.DecimalField(
        max_digits=10,
        decimal_places=7,
        min_value=-180,
        max_value=180,
        required=False,
        allow_null=True
    )
    notes = serializers.CharField(required=False, allow_blank=True)


class RouteStudentSerializer(serializers.Serializer):
    """Serializer for students at a specific stop with photos"""
    id = serializers.UUIDField()
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    full_name = serializers.SerializerMethodField()
    admission_number = serializers.CharField()
    grade = serializers.CharField(source='current_section.grade.name', allow_null=True)
    section = serializers.CharField(source='current_section.name', allow_null=True)
    photo_url = serializers.SerializerMethodField()
    parent_phone = serializers.SerializerMethodField()
    boarding_status = serializers.CharField(allow_null=True)

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}"

    def get_photo_url(self, obj):
        if hasattr(obj, 'photo') and obj.photo:
            request = self.context.get('request')
            if request:
                return sign_file_url(request, obj.photo)
        return None

    def get_parent_phone(self, obj):
        # Get primary parent phone
        parent = obj.parent_profiles.filter(is_primary_contact=True).first()
        if parent and parent.user:
            return parent.user.phone
        return None
