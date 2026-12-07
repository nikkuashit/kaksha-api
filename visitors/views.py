"""
Visitor Management Views and ViewSets
"""

from tenants.mixins import (
    FeatureGatedViewSetMixin, TenantScopedViewSetMixin, scope_by_organization, require_organization,
)
from accounts.permissions import IsStaffOrAdmin, IsSchoolAdmin
import logging

from kaksha.errors import client_message
from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.db.models import Q, Count, Case, When, IntegerField
from django.utils import timezone
from datetime import datetime, timedelta, date
from decimal import Decimal

from hr.models import EmployeeProfile
from .models import VisitorPurpose, Visitor, VisitorPass, VisitorFeedback
from .serializers import (
    VisitorPurposeSerializer,
    VisitorSerializer,
    VisitorPassListSerializer,
    VisitorPassDetailSerializer,
    VisitorPassCheckInSerializer,
    VisitorPassCheckOutSerializer,
    VisitorPassApproveSerializer,
    VisitorPassDenySerializer,
    QuickCheckInSerializer,
    VisitorFeedbackSerializer,
    VisitorReportSerializer,
)

logger = logging.getLogger(__name__)


class VisitorPurposeViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'visitors'
    """
    ViewSet for managing visitor purposes.

    Endpoints:
    - GET /visitors/purposes/ - List all purposes
    - POST /visitors/purposes/ - Create new purpose (admin only)
    - GET /visitors/purposes/{id}/ - Get purpose details
    - PUT/PATCH /visitors/purposes/{id}/ - Update purpose (admin only)
    - DELETE /visitors/purposes/{id}/ - Delete purpose (admin only)
    """
    queryset = VisitorPurpose.all_objects.all()
    serializer_class = VisitorPurposeSerializer
    permission_classes = [IsStaffOrAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'category', 'description']
    ordering_fields = ['display_order', 'name', 'created_at']
    ordering = ['display_order', 'name']

    def get_permissions(self):
        write = self.action in ('create', 'update', 'partial_update', 'destroy')
        self.permission_classes = [IsSchoolAdmin] if write else [IsStaffOrAdmin]
        return super().get_permissions()

    def get_queryset(self):
        """Filter active purposes by default."""
        queryset = super().get_queryset()

        # Filter by active status
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')
        else:
            queryset = queryset.filter(is_active=True)

        # Filter by category
        category = self.request.query_params.get('category')
        if category:
            queryset = queryset.filter(category=category)

        return queryset


class VisitorViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'visitors'
    """
    ViewSet for managing visitor profiles.

    Endpoints:
    - GET /visitors/visitors/ - List all visitors
    - POST /visitors/visitors/ - Create new visitor
    - GET /visitors/visitors/{id}/ - Get visitor details
    - PUT/PATCH /visitors/visitors/{id}/ - Update visitor
    - DELETE /visitors/visitors/{id}/ - Delete visitor
    - GET /visitors/visitors/{id}/passes/ - Get all passes for a visitor
    - POST /visitors/visitors/{id}/blacklist/ - Blacklist a visitor
    - POST /visitors/visitors/{id}/whitelist/ - Whitelist a visitor
    """
    queryset = Visitor.all_objects.all()
    serializer_class = VisitorSerializer
    permission_classes = [IsStaffOrAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'phone', 'email', 'company', 'id_proof_number']
    ordering_fields = ['name', 'created_at', 'total_visits']
    ordering = ['-created_at']

    def get_queryset(self):
        """Filter visitors with various options."""
        queryset = super().get_queryset()

        # Search by phone
        phone = self.request.query_params.get('phone')
        if phone:
            queryset = queryset.filter(phone__icontains=phone)

        # Filter blacklisted
        is_blacklisted = self.request.query_params.get('is_blacklisted')
        if is_blacklisted is not None:
            queryset = queryset.filter(is_blacklisted=is_blacklisted.lower() == 'true')

        # Filter whitelisted
        is_whitelisted = self.request.query_params.get('is_whitelisted')
        if is_whitelisted is not None:
            queryset = queryset.filter(is_whitelisted=is_whitelisted.lower() == 'true')

        return queryset

    def perform_create(self, serializer):
        """Set created_by and school when creating visitor."""
        serializer.save(created_by=self.request.user, organization=require_organization(self.request))

    @action(detail=True, methods=['get'])
    def passes(self, request, pk=None):
        """Get all visitor passes for this visitor."""
        visitor = self.get_object()
        passes = visitor.visitor_passes.all().order_by('-created_at')
        serializer = VisitorPassListSerializer(passes, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def blacklist(self, request, pk=None):
        """Blacklist a visitor."""
        visitor = self.get_object()
        reason = request.data.get('reason', '')

        visitor.is_blacklisted = True
        visitor.blacklist_reason = reason
        visitor.save()

        serializer = self.get_serializer(visitor)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def whitelist(self, request, pk=None):
        """Whitelist a visitor (VIP, regular vendor, etc.)."""
        visitor = self.get_object()

        visitor.is_whitelisted = True
        visitor.save()

        serializer = self.get_serializer(visitor)
        return Response(serializer.data)


class VisitorPassViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'visitors'
    """
    ViewSet for managing visitor passes.

    Endpoints:
    - GET /visitors/passes/ - List all passes
    - POST /visitors/passes/ - Create new pass (pre-registration)
    - GET /visitors/passes/{id}/ - Get pass details
    - PUT/PATCH /visitors/passes/{id}/ - Update pass
    - DELETE /visitors/passes/{id}/ - Delete pass

    Actions:
    - POST /visitors/passes/{id}/check_in/ - Check-in visitor
    - POST /visitors/passes/{id}/check_out/ - Check-out visitor
    - POST /visitors/passes/{id}/approve/ - Approve visitor pass
    - POST /visitors/passes/{id}/deny/ - Deny visitor entry
    - POST /visitors/passes/{id}/cancel/ - Cancel visitor pass
    - POST /visitors/passes/quick_checkin/ - Quick check-in (create visitor + pass + check-in)
    - GET /visitors/passes/today/ - Get today's visitors
    - GET /visitors/passes/currently_inside/ - Get visitors currently inside
    - GET /visitors/passes/expected/ - Get expected visitors
    """
    tenant_lookup = 'visitor__organization'
    queryset = VisitorPass.objects.select_related(
        'visitor', 'purpose', 'host', 'host__user', 'host__department', 'host__designation'
    ).all()
    permission_classes = [IsStaffOrAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        'pass_number', 'visitor__name', 'visitor__phone',
        'purpose__name', 'host__user__first_name', 'host__user__last_name'
    ]
    ordering_fields = ['created_at', 'check_in_time', 'check_out_time', 'expected_date']
    ordering = ['-created_at']

    def get_serializer_class(self):
        """Return appropriate serializer based on action."""
        if self.action == 'list':
            return VisitorPassListSerializer
        elif self.action in ['check_in']:
            return VisitorPassCheckInSerializer
        elif self.action == 'check_out':
            return VisitorPassCheckOutSerializer
        elif self.action == 'approve':
            return VisitorPassApproveSerializer
        elif self.action == 'deny':
            return VisitorPassDenySerializer
        elif self.action == 'quick_checkin':
            return QuickCheckInSerializer
        return VisitorPassDetailSerializer

    def get_queryset(self):
        """Filter visitor passes with various options."""
        queryset = super().get_queryset()

        # Filter by status
        status = self.request.query_params.get('status')
        if status:
            queryset = queryset.filter(status=status)

        # Filter by date range
        start_date = self.request.query_params.get('start_date')
        end_date = self.request.query_params.get('end_date')
        if start_date and end_date:
            queryset = queryset.filter(
                Q(check_in_time__date__range=[start_date, end_date]) |
                Q(expected_date__range=[start_date, end_date])
            )

        # Filter by purpose
        purpose_id = self.request.query_params.get('purpose')
        if purpose_id:
            queryset = queryset.filter(purpose_id=purpose_id)

        # Filter by host
        host_id = self.request.query_params.get('host')
        if host_id:
            queryset = queryset.filter(host_id=host_id)

        # Filter by visitor
        visitor_id = self.request.query_params.get('visitor')
        if visitor_id:
            queryset = queryset.filter(visitor_id=visitor_id)

        return queryset

    def perform_create(self, serializer):
        """Set created_by when creating pass."""
        require_organization(self.request)
        serializer.save(created_by=self.request.user)

    @action(detail=False, methods=['get'])
    def today(self, request):
        """Get all visitor passes for today."""
        today = date.today()
        passes = self.get_queryset().filter(
            Q(check_in_time__date=today) | Q(expected_date=today)
        ).order_by('-check_in_time', '-expected_time')

        serializer = VisitorPassListSerializer(passes, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def currently_inside(self, request):
        """Get visitors currently inside premises."""
        passes = self.get_queryset().filter(
            status='checked_in',
            check_out_time__isnull=True
        ).order_by('-check_in_time')

        serializer = VisitorPassListSerializer(passes, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def expected(self, request):
        """Get expected visitors (pre-registered)."""
        passes = self.get_queryset().filter(
            status='expected',
            expected_date__gte=date.today()
        ).order_by('expected_date', 'expected_time')

        serializer = VisitorPassListSerializer(passes, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def check_in(self, request, pk=None):
        """Check-in a visitor."""
        visitor_pass = self.get_object()
        serializer = VisitorPassCheckInSerializer(data=request.data)

        if serializer.is_valid():
            try:
                photo = serializer.validated_data.get('photo')

                # Update additional fields
                if 'items_brought_in' in serializer.validated_data:
                    visitor_pass.items_brought_in = serializer.validated_data['items_brought_in']
                if 'vehicle_number' in serializer.validated_data:
                    visitor_pass.vehicle_number = serializer.validated_data['vehicle_number']
                if 'vehicle_type' in serializer.validated_data:
                    visitor_pass.vehicle_type = serializer.validated_data['vehicle_type']
                if 'remarks' in serializer.validated_data:
                    visitor_pass.remarks = serializer.validated_data['remarks']

                visitor_pass.save()
                visitor_pass.check_in(user=request.user, photo=photo)

                detail_serializer = VisitorPassDetailSerializer(visitor_pass, context=self.get_serializer_context())
                return Response(detail_serializer.data)
            except Exception as e:
                return Response(
                    {'error': client_message(e, logger)},
                    status=status.HTTP_400_BAD_REQUEST
                )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'])
    def check_out(self, request, pk=None):
        """Check-out a visitor."""
        visitor_pass = self.get_object()
        serializer = VisitorPassCheckOutSerializer(data=request.data)

        if serializer.is_valid():
            try:
                # Update additional fields
                if 'items_taken_out' in serializer.validated_data:
                    visitor_pass.items_taken_out = serializer.validated_data['items_taken_out']
                if 'remarks' in serializer.validated_data:
                    visitor_pass.remarks = serializer.validated_data['remarks']

                visitor_pass.save()
                visitor_pass.check_out(user=request.user)

                detail_serializer = VisitorPassDetailSerializer(visitor_pass, context=self.get_serializer_context())
                return Response(detail_serializer.data)
            except Exception as e:
                return Response(
                    {'error': client_message(e, logger)},
                    status=status.HTTP_400_BAD_REQUEST
                )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """Approve a visitor pass."""
        visitor_pass = self.get_object()
        serializer = VisitorPassApproveSerializer(data=request.data)

        if serializer.is_valid():
            try:
                notes = serializer.validated_data.get('approval_notes', '')
                visitor_pass.approve(user=request.user, notes=notes)

                detail_serializer = VisitorPassDetailSerializer(visitor_pass, context=self.get_serializer_context())
                return Response(detail_serializer.data)
            except Exception as e:
                return Response(
                    {'error': client_message(e, logger)},
                    status=status.HTTP_400_BAD_REQUEST
                )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'])
    def deny(self, request, pk=None):
        """Deny a visitor entry."""
        visitor_pass = self.get_object()
        serializer = VisitorPassDenySerializer(data=request.data)

        if serializer.is_valid():
            try:
                reason = serializer.validated_data['denied_reason']
                visitor_pass.deny(reason=reason)

                detail_serializer = VisitorPassDetailSerializer(visitor_pass, context=self.get_serializer_context())
                return Response(detail_serializer.data)
            except Exception as e:
                return Response(
                    {'error': client_message(e, logger)},
                    status=status.HTTP_400_BAD_REQUEST
                )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Cancel a visitor pass."""
        visitor_pass = self.get_object()

        try:
            visitor_pass.cancel()
            detail_serializer = VisitorPassDetailSerializer(visitor_pass, context=self.get_serializer_context())
            return Response(detail_serializer.data)
        except Exception as e:
            return Response(
                {'error': client_message(e, logger)},
                status=status.HTTP_400_BAD_REQUEST
            )

    @action(detail=False, methods=['post'])
    def quick_checkin(self, request):
        """
        Quick check-in: Create visitor, create pass, and check-in all at once.
        Used at security gate for walk-in visitors.
        """
        serializer = QuickCheckInSerializer(data=request.data)

        if serializer.is_valid():
            try:
                organization = require_organization(request)
                purpose = VisitorPurpose.objects.filter(
                    pk=serializer.validated_data['purpose_id'], organization=organization
                ).first()
                if purpose is None:
                    raise ValueError('Purpose not found.')
                host_id = serializer.validated_data.get('host_id')
                if host_id and not EmployeeProfile.objects.filter(
                    pk=host_id, user__profile__organization=organization
                ).exists():
                    raise ValueError('Host not found.')

                # Check if visitor exists by phone (within this school)
                visitor = Visitor.objects.filter(
                    phone=serializer.validated_data['visitor_phone'], organization=organization
                ).first()

                # Create or update visitor
                if visitor:
                    # Update existing visitor
                    visitor.name = serializer.validated_data['visitor_name']
                    if serializer.validated_data.get('visitor_email'):
                        visitor.email = serializer.validated_data['visitor_email']
                    if serializer.validated_data.get('visitor_photo'):
                        visitor.photo = serializer.validated_data['visitor_photo']
                    if serializer.validated_data.get('company'):
                        visitor.company = serializer.validated_data['company']
                    visitor.save()
                else:
                    # Create new visitor
                    visitor = Visitor.objects.create(
                        name=serializer.validated_data['visitor_name'],
                        phone=serializer.validated_data['visitor_phone'],
                        email=serializer.validated_data.get('visitor_email', ''),
                        photo=serializer.validated_data.get('visitor_photo'),
                        id_proof_type=serializer.validated_data['id_proof_type'],
                        id_proof_number=serializer.validated_data['id_proof_number'],
                        company=serializer.validated_data.get('company', ''),
                        created_by=request.user,
                        organization=organization,
                    )

                # Create visitor pass
                visitor_pass = VisitorPass.objects.create(
                    visitor=visitor,
                    purpose=purpose,
                    purpose_details=serializer.validated_data.get('purpose_details', ''),
                    host_id=serializer.validated_data.get('host_id'),
                    items_brought_in=serializer.validated_data.get('items_brought_in', ''),
                    vehicle_number=serializer.validated_data.get('vehicle_number', ''),
                    vehicle_type=serializer.validated_data.get('vehicle_type', ''),
                    remarks=serializer.validated_data.get('remarks', ''),
                    created_by=request.user
                )

                # Check-in immediately
                photo = serializer.validated_data.get('visitor_photo')
                visitor_pass.check_in(user=request.user, photo=photo)

                detail_serializer = VisitorPassDetailSerializer(visitor_pass, context=self.get_serializer_context())
                return Response(detail_serializer.data, status=status.HTTP_201_CREATED)
            except Exception as e:
                return Response(
                    {'error': client_message(e, logger)},
                    status=status.HTTP_400_BAD_REQUEST
                )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get'])
    def reports(self, request):
        """
        Generate visitor reports by date range and purpose.
        Returns daily statistics.
        """
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')

        if not start_date or not end_date:
            return Response(
                {'error': 'start_date and end_date are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Convert to date objects
        try:
            start = datetime.strptime(start_date, '%Y-%m-%d').date()
            end = datetime.strptime(end_date, '%Y-%m-%d').date()
        except ValueError:
            return Response(
                {'error': 'Dates must be in YYYY-MM-DD format'},
                status=status.HTTP_400_BAD_REQUEST
            )
        if (end - start).days > 366:
            return Response({'error': 'Date range too large (max 366 days)'}, status=status.HTTP_400_BAD_REQUEST)

        # Generate daily reports
        reports = []
        current_date = start

        while current_date <= end:
            day_passes = scope_by_organization(VisitorPass.objects.all(), request, 'visitor__organization').filter(
                Q(check_in_time__date=current_date) | Q(expected_date=current_date)
            )

            # Calculate statistics
            total = day_passes.count()
            checked_in = day_passes.filter(status__in=['checked_in', 'checked_out']).count()
            checked_out = day_passes.filter(status='checked_out').count()
            currently_inside = day_passes.filter(
                status='checked_in',
                check_out_time__isnull=True
            ).count()

            # Group by purpose
            by_purpose = {}
            for purpose_pass in day_passes.values('purpose__name').annotate(count=Count('id')):
                by_purpose[purpose_pass['purpose__name']] = purpose_pass['count']

            reports.append({
                'date': current_date,
                'total_visitors': total,
                'checked_in': checked_in,
                'checked_out': checked_out,
                'currently_inside': currently_inside,
                'by_purpose': by_purpose
            })

            current_date += timedelta(days=1)

        serializer = VisitorReportSerializer(reports, many=True)
        return Response(serializer.data)


class VisitorFeedbackViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'visitors'
    """
    ViewSet for managing visitor feedback.

    Endpoints:
    - GET /visitors/feedback/ - List all feedback
    - POST /visitors/feedback/ - Submit feedback
    - GET /visitors/feedback/{id}/ - Get feedback details
    - PUT/PATCH /visitors/feedback/{id}/ - Update feedback
    - DELETE /visitors/feedback/{id}/ - Delete feedback
    """
    tenant_lookup = 'visitor_pass__visitor__organization'
    queryset = VisitorFeedback.objects.select_related('visitor_pass', 'visitor_pass__visitor').all()
    serializer_class = VisitorFeedbackSerializer
    permission_classes = [IsStaffOrAdmin]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['overall_rating', 'created_at']
    ordering = ['-created_at']

    def get_queryset(self):
        """Filter feedback."""
        queryset = super().get_queryset()

        # Filter by rating
        min_rating = self.request.query_params.get('min_rating')
        if min_rating:
            try:
                queryset = queryset.filter(overall_rating__gte=int(min_rating))
            except ValueError:
                from rest_framework.exceptions import ValidationError
                raise ValidationError({'min_rating': 'Must be an integer.'})

        # Filter by visitor pass
        visitor_pass_id = self.request.query_params.get('visitor_pass')
        if visitor_pass_id:
            queryset = queryset.filter(visitor_pass_id=visitor_pass_id)

        return queryset
