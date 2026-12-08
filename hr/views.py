"""
HR Views

API ViewSets for HR management:
- Departments and Designations (Admin management)
- Employee Profiles (Admin management with hierarchy view)
- Leave Types, Policies (Admin configuration)
- Leave Balances (Admin management, Staff view)
- Leave Requests (Staff apply, Managers approve)
"""

from academics.soft_delete import SoftDeleteActionsMixin, deleted_mode
from tenants.mixins import (
    FeatureGatedViewSetMixin,
    TenantScopedViewSetMixin,
    scope_by_organization,
    require_organization,
)
from accounts.permissions import (
    ACCOUNTANT, CLERK, COUNSELLOR, NURSE, SCHOOL_STAFF, IsSchoolAdmin, get_role, is_school_admin,
)
from rest_framework.permissions import BasePermission
from decimal import Decimal
from datetime import date
from math import radians, sin, cos, sqrt, atan2
from django.db.models import Sum, Q, Count
from django.utils import timezone
from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from transport.models import AttendanceLocation
from .models import (
    Department,
    Designation,
    EmployeeProfile,
    LeaveType,
    LeavePolicy,
    LeaveBalance,
    LeaveRequest,
    LeaveApproval,
    LeaveBalanceAuditLog,
    Holiday,
    StaffAttendance,
    AttendanceOverrideRequest,
)
from .serializers import (
    DepartmentSerializer,
    DesignationSerializer,
    EmployeeProfileSerializer,
    EmployeeHierarchySerializer,
    EmployeeCreateSerializer,
    EmployeeMinimalSerializer,
    LeaveTypeSerializer,
    LeavePolicySerializer,
    LeaveBalanceSerializer,
    LeaveBalanceSummarySerializer,
    LeaveBalanceAdjustmentSerializer,
    LeaveRequestSerializer,
    LeaveRequestDetailSerializer,
    LeaveRequestCreateSerializer,
    LeaveApprovalActionSerializer,
    LeaveBalanceAuditLogSerializer,
    HolidaySerializer,
    StaffAttendanceSerializer,
    StaffAttendanceCheckInSerializer,
    StaffAttendanceCheckOutSerializer,
    StaffAttendanceSummarySerializer,
    AttendanceOverrideRequestSerializer,
    AttendanceOverrideReviewSerializer,
)
import base64
import logging
import re

logger = logging.getLogger(__name__)


def is_hr_admin(user):
    """True if the user is an HR/school administrator (role based, NOT Django is_staff)."""
    return is_school_admin(user)


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def calculate_distance(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """
    Calculate distance between two GPS coordinates using Haversine formula.
    Returns distance in meters.
    """
    R = 6371000  # Earth's radius in meters

    # Convert to radians
    lat1_rad = radians(lat1)
    lat2_rad = radians(lat2)
    delta_lat = radians(lat2 - lat1)
    delta_lng = radians(lng2 - lng1)

    # Haversine formula
    a = sin(delta_lat / 2) ** 2 + cos(lat1_rad) * cos(lat2_rad) * sin(delta_lng / 2) ** 2
    c = 2 * atan2(sqrt(a), sqrt(1 - a))

    return R * c


def validate_geofence(latitude: float, longitude: float, organization=None) -> tuple:
    """
    Validate if given coordinates are within the geofence of the given school
    (organization). Another school's locations are never consulted; without a
    school there is nothing to check against.

    Returns:
        (within_geofence, location_info)
        - within_geofence: Boolean indicating if coordinates are within any active geofence
        - location_info: Dict with geofence details (location name, distance, radius)
    """
    try:
        # Get primary attendance location first
        locations_qs = (
            AttendanceLocation.all_objects.filter(organization=organization)
            if organization is not None else AttendanceLocation.all_objects.none()
        )
        primary_location = locations_qs.filter(
            is_primary=True,
            is_active=True
        ).first()

        if primary_location:
            distance = calculate_distance(
                latitude,
                longitude,
                float(primary_location.latitude),
                float(primary_location.longitude)
            )

            within_geofence = distance <= primary_location.radius_meters

            return within_geofence, {
                'location_name': primary_location.name,
                'location_id': str(primary_location.id),
                'distance_meters': round(distance, 2),
                'radius_meters': primary_location.radius_meters,
                'within_boundary': within_geofence
            }

        # If no primary location, check all active locations
        active_locations = locations_qs.filter(is_active=True)

        for location in active_locations:
            distance = calculate_distance(
                latitude,
                longitude,
                float(location.latitude),
                float(location.longitude)
            )

            if distance <= location.radius_meters:
                return True, {
                    'location_name': location.name,
                    'location_id': str(location.id),
                    'distance_meters': round(distance, 2),
                    'radius_meters': location.radius_meters,
                    'within_boundary': True
                }

        # Not within any geofence - return info about nearest location
        if active_locations.exists():
            nearest = None
            min_distance = float('inf')

            for location in active_locations:
                distance = calculate_distance(
                    latitude,
                    longitude,
                    float(location.latitude),
                    float(location.longitude)
                )
                if distance < min_distance:
                    min_distance = distance
                    nearest = location

            if nearest:
                return False, {
                    'location_name': nearest.name,
                    'location_id': str(nearest.id),
                    'distance_meters': round(min_distance, 2),
                    'radius_meters': nearest.radius_meters,
                    'within_boundary': False
                }

        # No locations configured
        return False, {
            'error': 'No attendance locations configured',
            'within_boundary': False
        }

    except Exception:
        logger.exception("Geofence validation failed")
        return False, {
            'error': 'Geofence validation error',
            'within_boundary': False
        }


def decode_base64_photo(photo_data: str) -> bytes:
    """
    Decode base64 photo data, handling data URI format.
    Accepts either raw base64 or data URI (e.g., "data:image/jpeg;base64,...")
    """
    # Strip data URI prefix if present
    if photo_data.startswith('data:'):
        # Handle format: data:image/jpeg;base64,<base64_data>
        match = re.match(r'data:[^;]+;base64,(.+)', photo_data, re.DOTALL)
        if match:
            photo_data = match.group(1)

    # Remove any whitespace, newlines, or other non-base64 characters
    # Keep only valid base64 characters: A-Z, a-z, 0-9, +, /, =
    photo_data = re.sub(r'[^A-Za-z0-9+/=]', '', photo_data)

    # Fix padding - base64 must be multiple of 4
    # If length % 4 == 1, it's invalid - trim the last character
    remainder = len(photo_data) % 4
    if remainder == 1:
        # Invalid length - trim last char (likely corruption)
        photo_data = photo_data[:-1]
    elif remainder == 2:
        photo_data += '=='
    elif remainder == 3:
        photo_data += '='

    return base64.b64decode(photo_data)


# =============================================================================
# DEPARTMENT VIEWSET
# =============================================================================

class DepartmentViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'hr'
    """
    ViewSet for managing departments.
    Admin users can CRUD, others can only read.
    """
    queryset = Department.all_objects.all()
    serializer_class = DepartmentSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'code']
    ordering_fields = ['name', 'department_type', 'created_at']
    ordering = ['name']

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            self.permission_classes = [IsAuthenticated]
        else:
            self.permission_classes = [IsSchoolAdmin]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by active status
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        # Filter by type
        dept_type = self.request.query_params.get('type')
        if dept_type:
            queryset = queryset.filter(department_type=dept_type)

        return queryset

    @action(detail=True, methods=['get'])
    def employees(self, request, pk=None):
        """Get all employees in a department."""
        department = self.get_object()
        employees = department.employees.filter(employment_status='active')
        serializer = EmployeeMinimalSerializer(employees, many=True)
        return Response(serializer.data)


# =============================================================================
# DESIGNATION VIEWSET
# =============================================================================

class DesignationViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'hr'
    """
    ViewSet for managing designations.
    Admin users can CRUD, others can only read.
    """
    queryset = Designation.all_objects.all()
    serializer_class = DesignationSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'code']
    ordering_fields = ['name', 'level', 'category']
    ordering = ['-level', 'name']

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            self.permission_classes = [IsAuthenticated]
        else:
            self.permission_classes = [IsSchoolAdmin]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by category
        category = self.request.query_params.get('category')
        if category:
            queryset = queryset.filter(category=category)

        # Filter by approval permission
        can_approve = self.request.query_params.get('can_approve_leave')
        if can_approve is not None:
            queryset = queryset.filter(can_approve_leave=can_approve.lower() == 'true')

        return queryset.filter(is_active=True)


# =============================================================================
# EMPLOYEE PROFILE VIEWSET
# =============================================================================

class StaffDirectoryAccess(BasePermission):
    """Employee list/retrieve/hierarchy: HR admins fully; other school staff roles get a minimal
    directory (see EmployeeProfileViewSet); parents, students and drivers get nothing."""
    message = 'You do not have access to the staff directory.'
    DIRECTORY_ROLES = (SCHOOL_STAFF, CLERK, ACCOUNTANT, COUNSELLOR, NURSE)

    def has_permission(self, request, view):
        role = get_role(request.user)
        return is_school_admin(request.user) or role in self.DIRECTORY_ROLES


class EmployeeProfileViewSet(SoftDeleteActionsMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin,
                             viewsets.ModelViewSet):
    required_feature = 'hr'
    """
    ViewSet for managing employee profiles. DELETE is a soft delete (deleted_at); POST <id>/restore/
    undoes it. Deleted staff are hidden unless an admin passes ?include_deleted=1 / ?only_deleted=1.
    """
    soft_delete_label = 'employee'
    queryset = EmployeeProfile.all_objects.select_related(
        'user', 'user__profile', 'department', 'designation', 'reports_to'
    )
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['employee_code', 'user__first_name', 'user__last_name', 'user__email']
    ordering_fields = ['user__first_name', 'joining_date', 'employee_code']
    ordering = ['user__first_name', 'user__last_name']

    def get_serializer_class(self):
        if self.action == 'create':
            return EmployeeCreateSerializer
        if self.action == 'hierarchy':
            return EmployeeHierarchySerializer
        if self.action == 'list' and not is_school_admin(self.request.user):
            from .serializers import EmployeeDirectorySerializer
            return EmployeeDirectorySerializer
        return EmployeeProfileSerializer

    def get_permissions(self):
        if self.action in ['my_profile', 'my_subordinates']:
            self.permission_classes = [IsAuthenticated]
        elif self.action in ['list', 'retrieve', 'hierarchy']:
            self.permission_classes = [StaffDirectoryAccess]
        else:
            self.permission_classes = [IsSchoolAdmin]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()
        if not is_school_admin(self.request.user):
            # Non-HR roles: the active-staff directory (list) or their own record, never exits/deleted.
            queryset = queryset.filter(deleted_at__isnull=True)
            if self.action in ('retrieve', 'hierarchy'):
                return queryset.filter(user=self.request.user)
            return queryset.filter(employment_status='active')
        mode = deleted_mode(self.request, self.action)
        if mode is None:
            queryset = queryset.filter(deleted_at__isnull=True)
        elif mode == 'only':
            queryset = queryset.filter(deleted_at__isnull=False)

        # Filter by department
        department_id = self.request.query_params.get('department')
        if department_id:
            queryset = queryset.filter(department_id=department_id)

        # Filter by designation
        designation_id = self.request.query_params.get('designation')
        if designation_id:
            queryset = queryset.filter(designation_id=designation_id)

        # Filter by status
        status_param = self.request.query_params.get('status')
        if status_param:
            queryset = queryset.filter(employment_status=status_param)
        elif self.action != 'restore' and mode != 'only':
            # Default to active employees
            queryset = queryset.filter(employment_status='active')

        # Filter by reports_to
        reports_to = self.request.query_params.get('reports_to')
        if reports_to:
            queryset = queryset.filter(reports_to_id=reports_to)

        return queryset

    @action(detail=False, methods=['get'])
    def my_profile(self, request):
        """Get current user's employee profile."""
        try:
            employee = request.user.employee_profile
            serializer = EmployeeProfileSerializer(employee)
            return Response(serializer.data)
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=False, methods=['get'])
    def my_subordinates(self, request):
        """Get current user's subordinates."""
        try:
            employee = request.user.employee_profile
            subordinates = employee.subordinates.filter(employment_status='active')

            # Optional: include indirect reports
            include_indirect = request.query_params.get('include_indirect', 'false').lower() == 'true'
            if include_indirect:
                subordinates = employee.get_subordinates(include_indirect=True)
                serializer = EmployeeMinimalSerializer(subordinates, many=True)
            else:
                serializer = EmployeeMinimalSerializer(subordinates, many=True)

            return Response(serializer.data)
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=True, methods=['get'])
    def hierarchy(self, request, pk=None):
        """Get employee's reporting hierarchy."""
        employee = self.get_object()
        serializer = EmployeeHierarchySerializer(employee)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def org_chart(self, request):
        """Get organizational chart data."""
        # Get top-level employees (no reports_to)
        top_employees = scope_by_organization(EmployeeProfile.objects.all(), request).filter(
            reports_to__isnull=True,
            employment_status='active'
        ).select_related('department', 'designation')

        def build_tree(employee):
            subordinates = employee.subordinates.filter(
                employment_status='active'
            ).select_related('department', 'designation')
            return {
                'id': str(employee.id),
                'name': employee.full_name,
                'designation': employee.designation.name if employee.designation else None,
                'department': employee.department.name if employee.department else None,
                'is_department_head': employee.is_department_head,
                'subordinates': [build_tree(sub) for sub in subordinates]
            }

        org_chart = [build_tree(emp) for emp in top_employees]
        return Response(org_chart)


# =============================================================================
# LEAVE TYPE VIEWSET
# =============================================================================

class LeaveTypeViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'hr'
    """ViewSet for managing leave types."""
    queryset = LeaveType.all_objects.all()
    serializer_class = LeaveTypeSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'code']
    ordering = ['display_order', 'name']

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            self.permission_classes = [IsAuthenticated]
        else:
            self.permission_classes = [IsSchoolAdmin]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by active
        is_active = self.request.query_params.get('is_active', 'true')
        if is_active.lower() == 'true':
            queryset = queryset.filter(is_active=True)

        # Filter by applyable - by default only show applyable leave types for non-admin
        # Admin can use ?is_applyable=all to see all leave types
        is_applyable = self.request.query_params.get('is_applyable', None)
        if is_applyable == 'all':
            # Admin wants to see all leave types (for calendar management)
            pass
        elif is_applyable == 'false':
            # Only calendar-only leave types
            queryset = queryset.filter(is_applyable=False)
        else:
            # Default: only show applyable leave types for staff applying leaves
            queryset = queryset.filter(is_applyable=True)

        # Filter by gender if user has employee profile
        if hasattr(self.request.user, 'profile'):
            gender = self.request.user.profile.gender
            if gender:
                queryset = queryset.filter(
                    Q(applicable_gender='all') | Q(applicable_gender=gender)
                )

        return queryset


# =============================================================================
# LEAVE POLICY VIEWSET
# =============================================================================

class LeavePolicyViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'hr'
    tenant_lookup = 'leave_type__organization'
    """ViewSet for managing leave policies."""
    queryset = LeavePolicy.objects.select_related('leave_type').prefetch_related('applicable_designations')
    serializer_class = LeavePolicySerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'leave_type__name']
    ordering = ['leave_type__name', '-effective_from']

    def get_permissions(self):
        if self.action in ['list', 'retrieve', 'my_policies']:
            self.permission_classes = [IsAuthenticated]
        else:
            self.permission_classes = [IsSchoolAdmin]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by leave type
        leave_type_id = self.request.query_params.get('leave_type')
        if leave_type_id:
            queryset = queryset.filter(leave_type_id=leave_type_id)

        # Filter by active and current date
        if self.request.query_params.get('current', 'false').lower() == 'true':
            today = date.today()
            queryset = queryset.filter(
                is_active=True,
                effective_from__lte=today
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=today)
            )

        return queryset

    @action(detail=False, methods=['get'])
    def my_policies(self, request):
        """Get leave policies applicable to current user."""
        try:
            employee = request.user.employee_profile
            today = date.today()

            # Get applicable policies
            policies = scope_by_organization(
                LeavePolicy.objects.all(), request, 'leave_type__organization'
            ).filter(
                is_active=True,
                effective_from__lte=today
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=today)
            ).filter(
                Q(applicable_to_all=True) | Q(applicable_designations=employee.designation)
            ).select_related('leave_type').distinct()

            serializer = LeavePolicySerializer(policies, many=True)
            return Response(serializer.data)
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )


# =============================================================================
# LEAVE BALANCE VIEWSET
# =============================================================================

class LeaveBalanceViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'hr'
    tenant_lookup = 'employee__organization'
    """ViewSet for managing leave balances."""
    queryset = LeaveBalance.objects.select_related('employee__user', 'leave_type')
    serializer_class = LeaveBalanceSerializer
    filter_backends = [filters.OrderingFilter]
    ordering = ['-year', 'leave_type__name']

    def get_permissions(self):
        if self.action in ['my_balances', 'my_summary']:
            self.permission_classes = [IsAuthenticated]
        else:
            self.permission_classes = [IsSchoolAdmin]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by employee
        employee_id = self.request.query_params.get('employee')
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)

        # Filter by year
        year = self.request.query_params.get('year')
        if year:
            queryset = queryset.filter(year=int(year))

        # Filter by leave type
        leave_type_id = self.request.query_params.get('leave_type')
        if leave_type_id:
            queryset = queryset.filter(leave_type_id=leave_type_id)

        return queryset

    @action(detail=False, methods=['get'])
    def my_balances(self, request):
        """Get current user's leave balances. Auto-initializes from policies if none exist."""
        try:
            employee = request.user.employee_profile
            year = int(request.query_params.get('year', date.today().year))

            # Check if balances exist for this employee and year
            balances = LeaveBalance.objects.filter(
                employee=employee,
                year=year
            ).select_related('leave_type')

            # If no balances exist, auto-initialize from applicable policies
            if not balances.exists():
                self._initialize_employee_balances(employee, year, request.user)
                # Re-fetch after initialization
                balances = LeaveBalance.objects.filter(
                    employee=employee,
                    year=year
                ).select_related('leave_type')

            serializer = LeaveBalanceSerializer(balances, many=True)
            return Response(serializer.data)
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

    def _initialize_employee_balances(self, employee, year, user):
        """Initialize leave balances for a single employee based on applicable policies."""
        today = date.today()

        # Get current active leave policies
        policies = scope_by_organization(
            LeavePolicy.objects.all(), self.request, 'leave_type__organization'
        ).filter(
            is_active=True,
            effective_from__lte=today
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=today)
        ).select_related('leave_type')

        for policy in policies:
            # Check if policy applies to this employee
            if not policy.is_applicable_to(employee):
                continue

            # Check if balance already exists
            if LeaveBalance.objects.filter(
                employee=employee,
                leave_type=policy.leave_type,
                year=year
            ).exists():
                continue

            # Calculate accrued quota based on accrual_type (yearly/monthly/quarterly)
            # This respects the credit policy set by admin
            annual_quota = policy.calculate_accrued_quota(employee.joining_date, year)

            # Get carryforward from previous year
            opening_balance = Decimal('0')
            if policy.carryforward_type != 'none':
                try:
                    prev_balance = LeaveBalance.objects.get(
                        employee=employee,
                        leave_type=policy.leave_type,
                        year=year - 1
                    )
                    carryforward = prev_balance.available_balance
                    if policy.carryforward_type == 'partial' and policy.max_carryforward_days:
                        carryforward = min(carryforward, policy.max_carryforward_days)
                    opening_balance = max(Decimal('0'), carryforward)
                except LeaveBalance.DoesNotExist:
                    pass

            # Create balance
            LeaveBalance.objects.create(
                employee=employee,
                leave_type=policy.leave_type,
                year=year,
                opening_balance=opening_balance,
                annual_quota=annual_quota,
                last_updated_by=user
            )

    @action(detail=False, methods=['get'])
    def my_summary(self, request):
        """Get current user's leave balance summary. Auto-initializes from policies if none exist."""
        try:
            employee = request.user.employee_profile
            year = int(request.query_params.get('year', date.today().year))

            # Check if balances exist for this employee and year
            balances = LeaveBalance.objects.filter(
                employee=employee,
                year=year
            ).select_related('leave_type')

            # If no balances exist, auto-initialize from applicable policies
            if not balances.exists():
                self._initialize_employee_balances(employee, year, request.user)
                # Re-fetch after initialization
                balances = LeaveBalance.objects.filter(
                    employee=employee,
                    year=year
                ).select_related('leave_type')

            total_available = sum(b.available_balance for b in balances)
            total_used = sum(b.used for b in balances)
            total_pending = sum(b.pending for b in balances)

            return Response({
                'year': year,
                'balances': LeaveBalanceSerializer(balances, many=True).data,
                'total_available': float(total_available),
                'total_used': float(total_used),
                'total_pending': float(total_pending)
            })
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=False, methods=['post'])
    def adjust(self, request):
        """Manual balance adjustment (Admin only)."""
        serializer = LeaveBalanceAdjustmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data

        try:
            balance = scope_by_organization(
                LeaveBalance.objects.all(), request, 'employee__organization'
            ).get(
                employee_id=data['employee_id'],
                leave_type_id=data['leave_type_id'],
                year=data['year']
            )
        except LeaveBalance.DoesNotExist:
            return Response(
                {'error': 'Leave balance not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Record audit log
        balance_before = balance.available_balance
        balance.adjustment += data['adjustment']
        balance.last_updated_by = request.user
        balance.save()

        LeaveBalanceAuditLog.objects.create(
            leave_balance=balance,
            action='adjusted',
            days_change=data['adjustment'],
            balance_before=balance_before,
            balance_after=balance.available_balance,
            notes=data['notes'],
            performed_by=request.user
        )

        return Response(LeaveBalanceSerializer(balance).data)

    @action(detail=False, methods=['post'])
    def initialize_year(self, request):
        """Initialize leave balances for a new year (Admin only)."""
        year = int(request.data.get('year', date.today().year))

        # Get all active employees
        employees = scope_by_organization(EmployeeProfile.objects.all(), request).filter(employment_status='active')

        # Get current leave policies
        today = date.today()
        policies = scope_by_organization(
            LeavePolicy.objects.all(), request, 'leave_type__organization'
        ).filter(
            is_active=True,
            effective_from__lte=today
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=today)
        ).select_related('leave_type')

        created_count = 0

        for employee in employees:
            for policy in policies:
                # Check if policy applies to this employee
                if not policy.is_applicable_to(employee):
                    continue

                # Check if balance already exists
                if LeaveBalance.objects.filter(
                    employee=employee,
                    leave_type=policy.leave_type,
                    year=year
                ).exists():
                    continue

                # Calculate prorated quota
                annual_quota = policy.calculate_prorated_quota(employee.joining_date, year)

                # Get carryforward from previous year
                opening_balance = Decimal('0')
                if policy.carryforward_type != 'none':
                    try:
                        prev_balance = LeaveBalance.objects.get(
                            employee=employee,
                            leave_type=policy.leave_type,
                            year=year - 1
                        )
                        carryforward = prev_balance.available_balance
                        if policy.carryforward_type == 'partial' and policy.max_carryforward_days:
                            carryforward = min(carryforward, policy.max_carryforward_days)
                        opening_balance = max(Decimal('0'), carryforward)
                    except LeaveBalance.DoesNotExist:
                        pass

                # Create balance
                LeaveBalance.objects.create(
                    employee=employee,
                    leave_type=policy.leave_type,
                    year=year,
                    opening_balance=opening_balance,
                    annual_quota=annual_quota,
                    last_updated_by=request.user
                )
                created_count += 1

        return Response({
            'message': f'Initialized {created_count} leave balances for year {year}'
        })


# =============================================================================
# LEAVE REQUEST VIEWSET
# =============================================================================

class LeaveRequestViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'hr'
    tenant_lookup = 'employee__organization'
    """ViewSet for leave requests."""
    permission_classes = [IsAuthenticated]
    queryset = LeaveRequest.objects.select_related(
        'employee__user', 'employee__department', 'employee__designation',
        'leave_type', 'current_approver__user'
    )
    filter_backends = [filters.OrderingFilter]
    ordering = ['-created_at']

    def get_serializer_class(self):
        if self.action == 'create':
            return LeaveRequestCreateSerializer
        if self.action == 'retrieve':
            return LeaveRequestDetailSerializer
        return LeaveRequestSerializer

    def create(self, request, *args, **kwargs):
        """Create a draft leave request and return the full representation (incl. id)."""
        if getattr(request.user, 'employee_profile', None) is None:
            return Response(
                {'error': 'Employee profile not found for your account. Please contact HR.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        leave_request = serializer.save()
        data = LeaveRequestDetailSerializer(
            leave_request, context=self.get_serializer_context()
        ).data
        return Response(data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        leave_request = self.get_object()
        if leave_request.employee.user_id != request.user.id or leave_request.status != 'draft':
            return Response(
                {'error': 'Only your own draft requests can be edited'},
                status=status.HTTP_403_FORBIDDEN
            )
        # Workflow fields are driven by submit/approve/reject/cancel only.
        protected = [
            f for f in ('status', 'employee', 'current_approver', 'final_approver',
                        'total_days', 'submitted_at')
            if f in request.data
        ]
        if protected:
            return Response(
                {'error': f"These fields cannot be edited directly: {', '.join(protected)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        """Only the owner may delete, and only drafts."""
        leave_request = self.get_object()
        if leave_request.employee.user_id != request.user.id:
            return Response(
                {'error': 'You can only delete your own leave requests'},
                status=status.HTTP_403_FORBIDDEN
            )
        if leave_request.status != 'draft':
            return Response(
                {'error': 'Only draft requests can be deleted. Cancel the request instead.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        leave_request.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user

        # If not admin, limit to own requests or requests pending approval
        if not is_hr_admin(user):
            try:
                employee = user.employee_profile
                queryset = queryset.filter(
                    Q(employee=employee) | Q(current_approver=employee)
                )
            except EmployeeProfile.DoesNotExist:
                queryset = queryset.none()

        # Filter by status
        status_param = self.request.query_params.get('status')
        if status_param:
            queryset = queryset.filter(status=status_param)

        # Filter by employee
        employee_id = self.request.query_params.get('employee')
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)

        # Filter by date range
        start_date = self.request.query_params.get('start_date')
        if start_date:
            queryset = queryset.filter(start_date__gte=start_date)

        end_date = self.request.query_params.get('end_date')
        if end_date:
            queryset = queryset.filter(end_date__lte=end_date)

        return queryset

    @action(detail=False, methods=['get'])
    def my_requests(self, request):
        """Get current user's leave requests."""
        try:
            employee = request.user.employee_profile
            queryset = LeaveRequest.objects.filter(employee=employee)

            # Filter by status
            status_param = request.query_params.get('status')
            if status_param:
                queryset = queryset.filter(status=status_param)

            # Filter by year
            year = request.query_params.get('year')
            if year:
                queryset = queryset.filter(start_date__year=int(year))

            serializer = LeaveRequestSerializer(queryset, many=True)
            return Response(serializer.data)
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=False, methods=['get'])
    def pending_approvals(self, request):
        """Get leave requests pending current user's approval."""
        try:
            employee = request.user.employee_profile
            queryset = LeaveRequest.objects.filter(
                current_approver=employee,
                status='pending'
            ).select_related('employee__user', 'leave_type')

            serializer = LeaveRequestSerializer(queryset, many=True)
            return Response(serializer.data)
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=True, methods=['post'])
    def submit(self, request, pk=None):
        """Submit a draft leave request (creates the approval chain and notifies once)."""
        leave_request = self.get_object()

        if leave_request.status != 'draft':
            return Response(
                {'error': 'Only draft requests can be submitted'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if leave_request.employee.user_id != request.user.id:
            return Response(
                {'error': 'You can only submit your own leave requests'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Check balance
        try:
            balance = LeaveBalance.objects.get(
                employee=leave_request.employee,
                leave_type=leave_request.leave_type,
                year=leave_request.start_date.year
            )
            if balance.available_balance < leave_request.total_days:
                return Response(
                    {'error': 'Insufficient leave balance'},
                    status=status.HTTP_400_BAD_REQUEST
                )
        except LeaveBalance.DoesNotExist:
            return Response(
                {'error': 'No leave balance found for this leave type'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not leave_request.get_approval_chain():
            return Response(
                {'error': 'No approver is available for this request. Please contact HR.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Model.submit() sets status, creates LeaveApproval rows (with admin
        # fallback), updates pending balance and sends the single notification.
        leave_request.submit(user=request.user)

        serializer = LeaveRequestDetailSerializer(leave_request)
        return Response(serializer.data)

    def _resolve_approval(self, request, leave_request):
        """
        Return (approval, error_response). Admins may act on any pending
        approval; other users only on approvals assigned to them.
        """
        employee = getattr(request.user, 'employee_profile', None)
        admin = is_hr_admin(request.user)

        if employee is None and not admin:
            return None, Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        if leave_request.status != 'pending':
            return None, Response(
                {'error': 'Only pending requests can be processed'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not admin and leave_request.current_approver != employee:
            return None, Response(
                {'error': 'You are not authorized to process this request'},
                status=status.HTTP_403_FORBIDDEN
            )

        approval = None
        if employee is not None:
            approval = LeaveApproval.objects.filter(
                leave_request=leave_request, approver=employee, status='pending'
            ).first()
        if approval is None and admin:
            approval = LeaveApproval.objects.filter(
                leave_request=leave_request, status='pending'
            ).first()
        if approval is None:
            return None, Response(
                {'error': 'No pending approval found'},
                status=status.HTTP_400_BAD_REQUEST
            )
        return approval, None

    @action(detail=True, methods=['post'])
    def process(self, request, pk=None):
        """
        Approve or reject a leave request.

        Deprecated: Use /approve/ or /reject/ endpoints instead.
        """
        leave_request = self.get_object()

        action_serializer = LeaveApprovalActionSerializer(data=request.data)
        action_serializer.is_valid(raise_exception=True)

        action = action_serializer.validated_data['action']
        comments = action_serializer.validated_data.get('comments', '')

        if action == 'reject' and not comments:
            return Response(
                {'error': 'Rejection reason is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        approval, error = self._resolve_approval(request, leave_request)
        if error:
            return error

        # Approval model methods send the notification
        if action == 'approve':
            approval.approve(comments=comments)
        else:
            approval.reject(comments=comments)

        leave_request.refresh_from_db()
        serializer = LeaveRequestDetailSerializer(leave_request)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """
        Approve a leave request.

        Request body:
        {
            "comments": "Approved. Have a good time."  // optional
        }
        """
        leave_request = self.get_object()
        comments = request.data.get('comments', '')

        approval, error = self._resolve_approval(request, leave_request)
        if error:
            return error

        approval.approve(comments=comments)

        leave_request.refresh_from_db()
        serializer = LeaveRequestDetailSerializer(leave_request)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        """
        Reject a leave request.

        Request body:
        {
            "comments": "Reason for rejection"  // required
        }
        """
        leave_request = self.get_object()
        comments = request.data.get('comments', '')

        if not comments:
            return Response(
                {'error': 'Rejection reason is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        approval, error = self._resolve_approval(request, leave_request)
        if error:
            return error

        approval.reject(comments=comments)

        leave_request.refresh_from_db()
        serializer = LeaveRequestDetailSerializer(leave_request)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """
        Cancel a leave request.

        Only the employee who requested leave can cancel their own request.
        Only draft or pending requests can be cancelled.
        """
        leave_request = self.get_object()

        # Check ownership or admin
        try:
            employee = request.user.employee_profile
            is_owner = leave_request.employee == employee
        except EmployeeProfile.DoesNotExist:
            is_owner = False

        if not is_owner and not is_hr_admin(request.user):
            return Response(
                {'error': 'You are not authorized to cancel this request'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Can only cancel draft or pending requests
        if leave_request.status not in ['draft', 'pending']:
            return Response(
                {'error': 'Only draft or pending requests can be cancelled'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Release pending balance if submitted
        if leave_request.status == 'pending':
            try:
                balance = LeaveBalance.objects.get(
                    employee=leave_request.employee,
                    leave_type=leave_request.leave_type,
                    year=leave_request.start_date.year
                )
                balance.pending -= leave_request.total_days
                balance.save()
            except LeaveBalance.DoesNotExist:
                pass

        leave_request.approvals.filter(status='pending').update(status='skipped')
        leave_request.status = 'cancelled'
        leave_request.save()

        # Send notification
        from .signals import send_leave_request_notification
        send_leave_request_notification(leave_request, 'cancelled')

        serializer = LeaveRequestDetailSerializer(leave_request)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def team_calendar(self, request):
        """Get team leave calendar for managers."""
        try:
            employee = request.user.employee_profile
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Get subordinates
        subordinates = employee.get_subordinates(include_indirect=True)
        subordinate_ids = [s.id for s in subordinates]

        # Get date range
        start_date = request.query_params.get('start_date', date.today().replace(day=1).isoformat())
        end_date = request.query_params.get('end_date')

        # Get approved leaves
        queryset = LeaveRequest.objects.filter(
            employee_id__in=subordinate_ids,
            status='approved',
            start_date__gte=start_date
        )
        if end_date:
            queryset = queryset.filter(end_date__lte=end_date)

        serializer = LeaveRequestSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def calendar(self, request):
        """
        Get leave calendar for all employees or filtered by department/employee.
        Admin can see all, managers see their team.
        Returns approved leaves for calendar visualization.
        """
        user = request.user

        # Base queryset - only approved leaves
        queryset = scope_by_organization(LeaveRequest.objects.all(), request, 'employee__organization').filter(status='approved').select_related(
            'employee__user', 'employee__department', 'employee__designation', 'leave_type'
        )

        # Admin sees all, others see their team
        if not is_hr_admin(user):
            try:
                employee = user.employee_profile
                # Get all subordinates (direct + indirect)
                subordinates = employee.get_subordinates(include_indirect=True)
                subordinate_ids = [s.id for s in subordinates]
                # Include own leaves
                subordinate_ids.append(employee.id)
                queryset = queryset.filter(employee_id__in=subordinate_ids)
            except EmployeeProfile.DoesNotExist:
                queryset = queryset.none()

        # Filter by department
        department_id = request.query_params.get('department')
        if department_id:
            queryset = queryset.filter(employee__department_id=department_id)

        # Filter by employee
        employee_id = request.query_params.get('employee')
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)

        # Filter by leave type
        leave_type_id = request.query_params.get('leave_type')
        if leave_type_id:
            queryset = queryset.filter(leave_type_id=leave_type_id)

        # Filter by date range (required for calendar views)
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')

        if start_date:
            queryset = queryset.filter(end_date__gte=start_date)
        if end_date:
            queryset = queryset.filter(start_date__lte=end_date)

        # Order by start date
        queryset = queryset.order_by('start_date')

        serializer = LeaveRequestSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def reports(self, request):
        """
        Generate leave reports with various filters.
        Returns aggregated statistics and detailed breakdowns.
        Admin only.
        """
        if not is_hr_admin(request.user):
            return Response(
                {'error': 'Admin access required'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Get filter parameters
        year = int(request.query_params.get('year', date.today().year))
        department_id = request.query_params.get('department')
        leave_type_id = request.query_params.get('leave_type')
        employee_id = request.query_params.get('employee')

        # Base queryset - approved leaves only for statistics
        queryset = scope_by_organization(
            LeaveRequest.objects.all(), request, 'employee__organization'
        ).filter(
            status='approved',
            start_date__year=year
        ).select_related('employee__user', 'employee__department', 'leave_type')

        # Apply filters
        if department_id:
            queryset = queryset.filter(employee__department_id=department_id)
        if leave_type_id:
            queryset = queryset.filter(leave_type_id=leave_type_id)
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)

        # Calculate statistics
        total_requests = queryset.count()
        total_days = queryset.aggregate(total=Sum('total_days'))['total'] or Decimal('0')

        # By leave type
        by_leave_type = []
        leave_types = scope_by_organization(LeaveType.objects.all(), request).filter(is_active=True)
        for leave_type in leave_types:
            type_requests = queryset.filter(leave_type=leave_type)
            type_count = type_requests.count()
            type_days = type_requests.aggregate(total=Sum('total_days'))['total'] or Decimal('0')
            if type_count > 0:
                by_leave_type.append({
                    'leave_type_id': str(leave_type.id),
                    'leave_type_name': leave_type.name,
                    'leave_type_code': leave_type.code,
                    'leave_type_color': leave_type.color,
                    'count': type_count,
                    'total_days': float(type_days),
                    'avg_days': float(type_days / type_count) if type_count > 0 else 0
                })

        # By department (if not filtered)
        by_department = []
        if not department_id:
            departments = scope_by_organization(Department.objects.all(), request).filter(is_active=True)
            for dept in departments:
                dept_requests = queryset.filter(employee__department=dept)
                dept_count = dept_requests.count()
                dept_days = dept_requests.aggregate(total=Sum('total_days'))['total'] or Decimal('0')
                if dept_count > 0:
                    by_department.append({
                        'department_id': str(dept.id),
                        'department_name': dept.name,
                        'count': dept_count,
                        'total_days': float(dept_days),
                        'avg_days': float(dept_days / dept_count) if dept_count > 0 else 0
                    })

        # By month (trend analysis)
        by_month = []
        for month in range(1, 13):
            month_requests = queryset.filter(start_date__month=month)
            month_count = month_requests.count()
            month_days = month_requests.aggregate(total=Sum('total_days'))['total'] or Decimal('0')
            by_month.append({
                'month': month,
                'month_name': date(year, month, 1).strftime('%B'),
                'count': month_count,
                'total_days': float(month_days)
            })

        # Top employees by leave days (if not filtered by employee)
        top_employees = []
        if not employee_id:
            employee_stats = queryset.values(
                'employee__id',
                'employee__user__first_name',
                'employee__user__last_name',
                'employee__employee_code',
                'employee__department__name',
                'employee__designation__name'
            ).annotate(
                total_days=Sum('total_days'),
                request_count=Count('id')
            ).order_by('-total_days')[:10]

            for emp_stat in employee_stats:
                top_employees.append({
                    'employee_id': str(emp_stat['employee__id']),
                    'employee_name': f"{emp_stat['employee__user__first_name']} {emp_stat['employee__user__last_name']}",
                    'employee_code': emp_stat['employee__employee_code'],
                    'department': emp_stat['employee__department__name'],
                    'designation': emp_stat['employee__designation__name'],
                    'total_days': float(emp_stat['total_days']),
                    'request_count': emp_stat['request_count']
                })

        # Employee utilization rate (for specific employee)
        utilization = None
        if employee_id:
            try:
                emp = scope_by_organization(EmployeeProfile.objects.all(), request).get(id=employee_id)
                balances = LeaveBalance.objects.filter(employee=emp, year=year)
                total_quota = sum(b.annual_quota for b in balances)
                total_used = sum(b.used for b in balances)
                utilization = {
                    'employee_name': emp.full_name,
                    'total_quota': float(total_quota),
                    'total_used': float(total_used),
                    'utilization_rate': float((total_used / total_quota * 100) if total_quota > 0 else 0),
                    'remaining': float(total_quota - total_used)
                }
            except EmployeeProfile.DoesNotExist:
                pass

        # Construct response
        report = {
            'year': year,
            'filters': {
                'department_id': department_id,
                'leave_type_id': leave_type_id,
                'employee_id': employee_id
            },
            'summary': {
                'total_requests': total_requests,
                'total_days': float(total_days),
                'avg_days_per_request': float(total_days / total_requests) if total_requests > 0 else 0
            },
            'by_leave_type': by_leave_type,
            'by_department': by_department,
            'by_month': by_month,
            'top_employees': top_employees,
            'utilization': utilization
        }

        return Response(report)

    @action(detail=False, methods=['get'])
    def export_report(self, request):
        """
        Export leave report as CSV.
        Admin only.
        """
        import csv
        from django.http import HttpResponse

        if not is_hr_admin(request.user):
            return Response(
                {'error': 'Admin access required'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Get filter parameters
        year = int(request.query_params.get('year', date.today().year))
        department_id = request.query_params.get('department')
        leave_type_id = request.query_params.get('leave_type')
        status_filter = request.query_params.get('status', 'approved')

        # Base queryset
        queryset = scope_by_organization(
            LeaveRequest.objects.all(), request, 'employee__organization'
        ).filter(
            start_date__year=year
        ).select_related('employee__user', 'employee__department', 'employee__designation', 'leave_type')

        # Apply filters
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        if department_id:
            queryset = queryset.filter(employee__department_id=department_id)
        if leave_type_id:
            queryset = queryset.filter(leave_type_id=leave_type_id)

        queryset = queryset.order_by('start_date')

        # Create CSV response
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="leave_report_{year}.csv"'

        writer = csv.writer(response)
        writer.writerow([
            'Employee Code', 'Employee Name', 'Department', 'Designation',
            'Leave Type', 'Start Date', 'End Date', 'Total Days',
            'Status', 'Submitted At', 'Current Approver'
        ])

        for request_obj in queryset:
            writer.writerow([
                request_obj.employee.employee_code,
                request_obj.employee.full_name,
                request_obj.employee.department.name if request_obj.employee.department else '',
                request_obj.employee.designation.name if request_obj.employee.designation else '',
                request_obj.leave_type.name,
                request_obj.start_date.isoformat(),
                request_obj.end_date.isoformat(),
                float(request_obj.total_days),
                request_obj.status,
                request_obj.submitted_at.isoformat() if request_obj.submitted_at else '',
                request_obj.current_approver.full_name if request_obj.current_approver else ''
            ])

        return response


# =============================================================================
# LEAVE BALANCE AUDIT LOG VIEWSET
# =============================================================================

class LeaveBalanceAuditLogViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    required_feature = 'hr'
    tenant_lookup = 'leave_balance__employee__organization'
    """ViewSet for viewing leave balance audit logs (Admin only)."""
    queryset = LeaveBalanceAuditLog.objects.select_related(
        'leave_balance__employee__user', 'leave_balance__leave_type', 'performed_by'
    )
    serializer_class = LeaveBalanceAuditLogSerializer
    permission_classes = [IsSchoolAdmin]
    filter_backends = [filters.OrderingFilter]
    ordering = ['-created_at']

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by employee
        employee_id = self.request.query_params.get('employee')
        if employee_id:
            queryset = queryset.filter(leave_balance__employee_id=employee_id)

        # Filter by action
        action = self.request.query_params.get('action')
        if action:
            queryset = queryset.filter(action=action)

        return queryset


# =============================================================================
# HOLIDAY VIEWSET
# =============================================================================

class HolidayViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'hr'
    """ViewSet for managing holidays."""
    queryset = Holiday.all_objects.prefetch_related('applicable_departments')
    serializer_class = HolidaySerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name']
    ordering = ['date']

    def get_permissions(self):
        if self.action in ['list', 'retrieve', 'upcoming']:
            self.permission_classes = [IsAuthenticated]
        else:
            self.permission_classes = [IsSchoolAdmin]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by year
        year = self.request.query_params.get('year')
        if year:
            queryset = queryset.filter(year=int(year))

        # Filter by type
        holiday_type = self.request.query_params.get('type')
        if holiday_type:
            queryset = queryset.filter(holiday_type=holiday_type)

        return queryset

    @action(detail=False, methods=['get'])
    def upcoming(self, request):
        """Get upcoming holidays."""
        today = date.today()
        limit = int(request.query_params.get('limit', 5))

        holidays = scope_by_organization(Holiday.objects.all(), request).filter(
            date__gte=today
        ).order_by('date')[:limit]

        serializer = HolidaySerializer(holidays, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def by_year(self, request):
        """Get all holidays grouped by year."""
        years = scope_by_organization(Holiday.objects.all(), request).values_list('year', flat=True).distinct().order_by('-year')

        result = {}
        for year in years:
            holidays = scope_by_organization(Holiday.objects.all(), request).filter(year=year)
            result[year] = HolidaySerializer(holidays, many=True).data

        return Response(result)


# =============================================================================
# STAFF ATTENDANCE VIEWSET
# =============================================================================

import base64
from django.core.files.base import ContentFile

class StaffAttendanceViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'hr'
    tenant_lookup = 'employee__organization'
    """
    ViewSet for staff attendance with geo-selfie check-in/check-out.

    Endpoints:
    - GET /api/hr/staff-attendance/ - List attendance (admin sees all, staff sees own)
    - GET /api/hr/staff-attendance/my_attendance/ - Current user's attendance records
    - GET /api/hr/staff-attendance/today/ - Today's attendance record
    - POST /api/hr/staff-attendance/check_in/ - Check in with photo and location
    - POST /api/hr/staff-attendance/check_out/ - Check out with photo and location
    - GET /api/hr/staff-attendance/summary/ - Attendance summary for a period
    """
    queryset = StaffAttendance.objects.select_related('employee__user', 'employee__department')
    serializer_class = StaffAttendanceSerializer
    filter_backends = [filters.OrderingFilter]
    ordering = ['-date', '-check_in_time']

    def get_permissions(self):
        # Staff may read their own attendance and use check_in / check_out /
        # request_override. Creating, editing or deleting records, manual
        # overrides and the all-staff report are admin-only.
        if self.action in ('create', 'update', 'partial_update', 'destroy',
                           'manual_override', 'admin_report'):
            self.permission_classes = [IsSchoolAdmin]
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user

        # Admin sees all, staff sees only their own
        if not is_hr_admin(user):
            try:
                employee = user.employee_profile
                queryset = queryset.filter(employee=employee)
            except EmployeeProfile.DoesNotExist:
                queryset = queryset.none()

        # Filter by date range
        start_date = self.request.query_params.get('start_date')
        if start_date:
            queryset = queryset.filter(date__gte=start_date)

        end_date = self.request.query_params.get('end_date')
        if end_date:
            queryset = queryset.filter(date__lte=end_date)

        # Filter by employee (admin only)
        employee_id = self.request.query_params.get('employee')
        if employee_id and is_hr_admin(user):
            queryset = queryset.filter(employee_id=employee_id)

        # Filter by status
        status_param = self.request.query_params.get('status')
        if status_param:
            queryset = queryset.filter(status=status_param)

        return queryset

    @action(detail=False, methods=['get'])
    def my_attendance(self, request):
        """Get current user's attendance records."""
        try:
            employee = request.user.employee_profile
            queryset = StaffAttendance.objects.filter(employee=employee)

            # Filter by date range
            start_date = request.query_params.get('start_date')
            if start_date:
                queryset = queryset.filter(date__gte=start_date)

            end_date = request.query_params.get('end_date')
            if end_date:
                queryset = queryset.filter(date__lte=end_date)

            # Default to current month
            if not start_date and not end_date:
                today = date.today()
                queryset = queryset.filter(
                    date__year=today.year,
                    date__month=today.month
                )

            queryset = queryset.order_by('-date')
            serializer = StaffAttendanceSerializer(queryset, many=True)
            return Response(serializer.data)
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=False, methods=['get'])
    def today(self, request):
        """Get today's attendance record for current user."""
        try:
            employee = request.user.employee_profile
            today = date.today()

            try:
                attendance = StaffAttendance.objects.get(
                    employee=employee,
                    date=today
                )
                serializer = StaffAttendanceSerializer(attendance)
                return Response(serializer.data)
            except StaffAttendance.DoesNotExist:
                return Response({
                    'has_checked_in': False,
                    'has_checked_out': False,
                    'date': today.isoformat(),
                    'message': 'No attendance record for today'
                })
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=False, methods=['post'])
    def check_in(self, request):
        """Check in with photo and geolocation."""
        try:
            employee = request.user.employee_profile
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        today = date.today()

        # Check if already checked in today
        existing = StaffAttendance.objects.filter(
            employee=employee,
            date=today
        ).first()

        if existing and existing.check_in_time:
            return Response(
                {'error': 'Already checked in today', 'attendance': StaffAttendanceSerializer(existing).data},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validate request data
        serializer = StaffAttendanceCheckInSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        # Validate geofence
        within_geofence, geofence_info = validate_geofence(
            float(data['latitude']),
            float(data['longitude']),
            getattr(request, 'organization', None),
        )

        # Allow check-in even if outside geofence, but flag it
        # Admin can review and override later if needed
        if not within_geofence and 'error' not in geofence_info:
            # Add warning to notes
            notes = f"Check-in outside geofence. Distance: {geofence_info.get('distance_meters', 'N/A')}m from {geofence_info.get('location_name', 'school')}. Allowed radius: {geofence_info.get('radius_meters', 'N/A')}m."
        else:
            notes = ''

        # Process base64 photo (handles data URI format)
        photo_data = data['photo']
        photo_file = ContentFile(
            decode_base64_photo(photo_data),
            name=f'checkin_{employee.employee_code}_{today.isoformat()}.jpg'
        )

        # Create or update attendance record
        if existing:
            attendance = existing
            attendance.check_in_time = timezone.now()
            attendance.check_in_photo = photo_file
            attendance.check_in_latitude = data['latitude']
            attendance.check_in_longitude = data['longitude']
            attendance.check_in_within_geofence = within_geofence
            attendance.status = 'checked_in'
            if notes:
                attendance.notes = notes
            attendance.save()
        else:
            attendance = StaffAttendance.objects.create(
                employee=employee,
                date=today,
                check_in_time=timezone.now(),
                check_in_photo=photo_file,
                check_in_latitude=data['latitude'],
                check_in_longitude=data['longitude'],
                check_in_within_geofence=within_geofence,
                status='checked_in',
                notes=notes
            )

        response_data = StaffAttendanceSerializer(attendance).data
        response_data['geofence_info'] = geofence_info

        return Response(
            response_data,
            status=status.HTTP_201_CREATED
        )

    @action(detail=False, methods=['post'])
    def check_out(self, request):
        """Check out with photo and geolocation."""
        try:
            employee = request.user.employee_profile
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        today = date.today()

        # Check if checked in today
        try:
            attendance = StaffAttendance.objects.get(
                employee=employee,
                date=today
            )
        except StaffAttendance.DoesNotExist:
            return Response(
                {'error': 'No check-in record found for today'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not attendance.check_in_time:
            return Response(
                {'error': 'You must check in before checking out'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if attendance.check_out_time:
            return Response(
                {'error': 'Already checked out today', 'attendance': StaffAttendanceSerializer(attendance).data},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validate request data
        serializer = StaffAttendanceCheckOutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        # Validate geofence
        within_geofence, geofence_info = validate_geofence(
            float(data['latitude']),
            float(data['longitude']),
            getattr(request, 'organization', None),
        )

        # Allow check-out even if outside geofence, but flag it
        if not within_geofence and 'error' not in geofence_info:
            # Add warning to notes
            checkout_note = f"Check-out outside geofence. Distance: {geofence_info.get('distance_meters', 'N/A')}m from {geofence_info.get('location_name', 'school')}. Allowed radius: {geofence_info.get('radius_meters', 'N/A')}m."
            if attendance.notes:
                attendance.notes += f"\n{checkout_note}"
            else:
                attendance.notes = checkout_note

        # Process base64 photo (handles data URI format)
        photo_data = data['photo']
        photo_file = ContentFile(
            decode_base64_photo(photo_data),
            name=f'checkout_{employee.employee_code}_{today.isoformat()}.jpg'
        )

        # Update attendance record
        attendance.check_out_time = timezone.now()
        attendance.check_out_photo = photo_file
        attendance.check_out_latitude = data['latitude']
        attendance.check_out_longitude = data['longitude']
        attendance.check_out_within_geofence = within_geofence
        attendance.status = 'checked_out'

        # Calculate hours worked
        if attendance.check_in_time and attendance.check_out_time:
            duration = attendance.check_out_time - attendance.check_in_time
            hours = Decimal(str(duration.total_seconds() / 3600))
            attendance.hours_worked = round(hours, 2)

        attendance.save()

        response_data = StaffAttendanceSerializer(attendance).data
        response_data['geofence_info'] = geofence_info

        return Response(response_data)

    @action(detail=False, methods=['get'])
    def summary(self, request):
        """Get attendance summary for current user."""
        try:
            employee = request.user.employee_profile
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Get date range (default to current month)
        today = date.today()
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')

        if not start_date:
            start_date = today.replace(day=1)
        else:
            start_date = date.fromisoformat(start_date)

        if not end_date:
            end_date = today
        else:
            end_date = date.fromisoformat(end_date)

        # Get attendance records
        records = StaffAttendance.objects.filter(
            employee=employee,
            date__gte=start_date,
            date__lte=end_date
        )

        # Calculate summary
        total_days = (end_date - start_date).days + 1
        present_days = records.filter(status__in=['checked_in', 'checked_out']).count()
        absent_days = records.filter(status='absent').count()
        on_leave_days = records.filter(status='on_leave').count()
        half_days = records.filter(status='half_day').count()

        # Calculate total hours
        total_hours = records.exclude(hours_worked__isnull=True).aggregate(
            total=Sum('hours_worked')
        )['total'] or Decimal('0')

        avg_hours = total_hours / present_days if present_days > 0 else Decimal('0')

        # Working days calculation (assuming 5-day work week)
        working_days = sum(
            1 for i in range(total_days)
            if (start_date + timezone.timedelta(days=i)).weekday() < 5
        )

        attendance_percentage = (present_days / working_days * 100) if working_days > 0 else Decimal('0')

        summary_data = {
            'total_days': total_days,
            'working_days': working_days,
            'present_days': present_days,
            'absent_days': absent_days,
            'on_leave_days': on_leave_days,
            'half_days': half_days,
            'total_hours_worked': float(total_hours),
            'avg_hours_per_day': float(round(avg_hours, 2)),
            'attendance_percentage': float(round(attendance_percentage, 2)),
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat()
        }

        return Response(summary_data)

    @action(detail=True, methods=['post'], permission_classes=[IsSchoolAdmin])
    def manual_override(self, request, pk=None):
        """
        Admin action to manually override attendance record.
        Allows correcting attendance for exceptional cases (FR32).
        """
        attendance = self.get_object()

        # Validate request data
        override_status = request.data.get('status')
        notes = request.data.get('notes', '')

        if not override_status:
            return Response(
                {'error': 'Status field is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        valid_statuses = ['checked_in', 'checked_out', 'absent', 'on_leave', 'half_day']
        if override_status not in valid_statuses:
            return Response(
                {'error': f'Invalid status. Must be one of: {", ".join(valid_statuses)}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Record who made the override
        override_note = f"\n--- ADMIN OVERRIDE by {request.user.get_full_name() or request.user.username} on {timezone.now().strftime('%Y-%m-%d %H:%M:%S')} ---\nStatus changed to: {override_status}\nReason: {notes}"

        if attendance.notes:
            attendance.notes += override_note
        else:
            attendance.notes = override_note.strip()

        attendance.status = override_status
        attendance.save()

        return Response({
            'message': 'Attendance record updated successfully',
            'attendance': StaffAttendanceSerializer(attendance).data
        })

    @action(detail=False, methods=['get'], permission_classes=[IsSchoolAdmin])
    def admin_report(self, request):
        """
        Admin endpoint to view attendance reports for all staff.
        Supports filtering by date, department, employee, status.
        """
        queryset = scope_by_organization(
            StaffAttendance.objects.all(), request, 'employee__organization'
        ).select_related(
            'employee__user', 'employee__department', 'employee__designation'
        )

        # Date filter (required)
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')

        if not start_date or not end_date:
            # Default to current month
            today = date.today()
            start_date = today.replace(day=1).isoformat()
            last_day = (today.replace(day=28) + timezone.timedelta(days=4)).replace(day=1) - timezone.timedelta(days=1)
            end_date = last_day.isoformat()

        queryset = queryset.filter(date__gte=start_date, date__lte=end_date)

        # Department filter
        department_id = request.query_params.get('department')
        if department_id:
            queryset = queryset.filter(employee__department_id=department_id)

        # Employee filter
        employee_id = request.query_params.get('employee')
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)

        # Status filter
        status_filter = request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        # Geofence violation filter
        geofence_violations = request.query_params.get('geofence_violations')
        if geofence_violations == 'true':
            queryset = queryset.filter(
                Q(check_in_within_geofence=False) | Q(check_out_within_geofence=False)
            )

        # Order by date descending
        queryset = queryset.order_by('-date', 'employee__user__first_name')

        # Calculate summary statistics
        total_records = queryset.count()
        total_present = queryset.filter(status__in=['checked_in', 'checked_out']).count()
        total_absent = queryset.filter(status='absent').count()
        total_on_leave = queryset.filter(status='on_leave').count()
        geofence_violation_count = queryset.filter(
            Q(check_in_within_geofence=False) | Q(check_out_within_geofence=False)
        ).count()

        total_hours = queryset.exclude(hours_worked__isnull=True).aggregate(
            total=Sum('hours_worked')
        )['total'] or Decimal('0')

        # Serialize attendance records
        serializer = StaffAttendanceSerializer(queryset, many=True)

        return Response({
            'summary': {
                'total_records': total_records,
                'present': total_present,
                'absent': total_absent,
                'on_leave': total_on_leave,
                'geofence_violations': geofence_violation_count,
                'total_hours_worked': float(total_hours),
                'start_date': start_date,
                'end_date': end_date,
            },
            'records': serializer.data
        })

    @action(detail=False, methods=['get'])
    def geo_fence(self, request):
        """
        Get geofence configuration for attendance check-in.
        Returns active attendance locations with coordinates and radius.
        """
        # Get all active attendance locations
        locations = scope_by_organization(AttendanceLocation.all_objects.all(), request).filter(is_active=True)

        locations_data = [
            {
                'id': str(location.id),
                'name': location.name,
                'description': location.description,
                'latitude': float(location.latitude),
                'longitude': float(location.longitude),
                'radius_meters': location.radius_meters,
                'is_primary': location.is_primary
            }
            for location in locations
        ]

        # Get primary location (if exists)
        primary = locations.filter(is_primary=True).first()
        primary_data = None
        if primary:
            primary_data = {
                'id': str(primary.id),
                'name': primary.name,
                'description': primary.description,
                'latitude': float(primary.latitude),
                'longitude': float(primary.longitude),
                'radius_meters': primary.radius_meters
            }

        return Response({
            'primary_location': primary_data,
            'all_locations': locations_data,
            'tolerance_meters': 50  # Additional tolerance beyond radius
        })

    @action(detail=True, methods=['post'])
    def request_override(self, request, pk=None):
        """
        Request manual override for attendance outside geofence.
        Staff can request admin approval when check-in/out was outside boundary.
        """
        attendance = self.get_object()

        # Check if user owns this attendance record
        try:
            employee = request.user.employee_profile
            if attendance.employee != employee and not is_hr_admin(request.user):
                return Response(
                    {'error': 'You can only request override for your own attendance'},
                    status=status.HTTP_403_FORBIDDEN
                )
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Check if there's already a pending override request
        existing = AttendanceOverrideRequest.objects.filter(
            attendance=attendance,
            status='pending'
        ).exists()

        if existing:
            return Response(
                {'error': 'A pending override request already exists for this attendance record'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validate request data
        reason = request.data.get('reason', '')
        if not reason:
            return Response(
                {'error': 'Reason is required for override request'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Create override request
        override_request = AttendanceOverrideRequest.objects.create(
            attendance=attendance,
            reason=reason
        )

        return Response(
            AttendanceOverrideRequestSerializer(override_request).data,
            status=status.HTTP_201_CREATED
        )


# =============================================================================
# ATTENDANCE OVERRIDE REQUEST VIEWSET
# =============================================================================

class AttendanceOverrideRequestViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'hr'
    tenant_lookup = 'attendance__employee__organization'
    """
    ViewSet for attendance override requests.

    Endpoints:
    - GET /api/hr/attendance-override-requests/ - List override requests
    - GET /api/hr/attendance-override-requests/my_requests/ - Current user's override requests
    - GET /api/hr/attendance-override-requests/pending/ - Pending requests (admin only)
    - POST /api/hr/attendance-override-requests/{id}/review/ - Review request (admin only)
    """
    queryset = AttendanceOverrideRequest.objects.select_related(
        'attendance__employee__user',
        'reviewed_by'
    )
    serializer_class = AttendanceOverrideRequestSerializer
    filter_backends = [filters.OrderingFilter]
    ordering = ['-created_at']

    def get_permissions(self):
        # Staff file requests through StaffAttendance.request_override; the
        # generic CRUD on this resource (and review) is admin-only.
        if self.action in ('list', 'retrieve', 'my_requests'):
            self.permission_classes = [IsAuthenticated]
        else:
            self.permission_classes = [IsSchoolAdmin]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user

        # Non-admin users see only their own requests
        if not is_hr_admin(user):
            try:
                employee = user.employee_profile
                queryset = queryset.filter(attendance__employee=employee)
            except EmployeeProfile.DoesNotExist:
                queryset = queryset.none()

        # Filter by status
        status_param = self.request.query_params.get('status')
        if status_param:
            queryset = queryset.filter(status=status_param)

        return queryset

    @action(detail=False, methods=['get'])
    def my_requests(self, request):
        """Get current user's override requests."""
        try:
            employee = request.user.employee_profile
            queryset = AttendanceOverrideRequest.objects.filter(
                attendance__employee=employee
            ).select_related('attendance', 'reviewed_by')

            # Filter by status
            status_param = request.query_params.get('status')
            if status_param:
                queryset = queryset.filter(status=status_param)

            queryset = queryset.order_by('-created_at')
            serializer = AttendanceOverrideRequestSerializer(queryset, many=True)
            return Response(serializer.data)
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'Employee profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=False, methods=['get'], permission_classes=[IsSchoolAdmin])
    def pending(self, request):
        """Get pending override requests (admin only)."""
        queryset = scope_by_organization(
            AttendanceOverrideRequest.objects.all(), request, 'attendance__employee__organization'
        ).filter(
            status='pending'
        ).select_related('attendance__employee__user', 'reviewed_by')

        queryset = queryset.order_by('created_at')
        serializer = AttendanceOverrideRequestSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], permission_classes=[IsSchoolAdmin])
    def review(self, request, pk=None):
        """
        Review (approve/reject) an override request (admin only).

        Request body:
        {
            "action": "approve" or "reject",
            "admin_comments": "Optional comments"
        }
        """
        override_request = self.get_object()

        if override_request.status != 'pending':
            return Response(
                {'error': 'Only pending requests can be reviewed'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validate request data
        serializer = AttendanceOverrideReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        action = serializer.validated_data['action']
        admin_comments = serializer.validated_data.get('admin_comments', '')

        # Update override request
        override_request.status = 'approved' if action == 'approve' else 'rejected'
        override_request.reviewed_by = request.user
        override_request.reviewed_at = timezone.now()
        override_request.admin_comments = admin_comments
        override_request.save()

        # If approved, update attendance record notes
        if action == 'approve':
            attendance = override_request.attendance
            override_note = f"\n--- OVERRIDE APPROVED by {request.user.get_full_name() or request.user.username} on {timezone.now().strftime('%Y-%m-%d %H:%M:%S')} ---\nReason: {override_request.reason}\nAdmin Comments: {admin_comments}"

            if attendance.notes:
                attendance.notes += override_note
            else:
                attendance.notes = override_note.strip()

            # Mark as within geofence if both check-in and check-out are flagged
            if not attendance.check_in_within_geofence:
                attendance.check_in_within_geofence = True
            if attendance.check_out_time and not attendance.check_out_within_geofence:
                attendance.check_out_within_geofence = True

            attendance.save()

        return Response(
            AttendanceOverrideRequestSerializer(override_request).data
        )
