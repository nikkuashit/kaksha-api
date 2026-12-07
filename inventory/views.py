"""
ViewSets for Inventory App
"""

import logging

from kaksha.errors import client_message
from django.core.exceptions import ObjectDoesNotExist
from tenants.mixins import FeatureGatedViewSetMixin, TenantScopedViewSetMixin, require_organization
from accounts.permissions import IsStaffOrAdmin, IsSchoolAdmin
from datetime import date
from decimal import Decimal
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.db.models import Q, Count, Sum
from django.utils import timezone

logger = logging.getLogger(__name__)

from .models import (
    AssetCategory,
    AssetLocation,
    Asset,
    AssetMaintenance,
    AssetTransfer
)
from .serializers import (
    AssetCategorySerializer,
    AssetLocationSerializer,
    AssetSerializer,
    AssetListSerializer,
    AssetDetailSerializer,
    AssetMaintenanceSerializer,
    AssetTransferSerializer
)


class AssetCategoryViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'inventory'
    """
    ViewSet for managing asset categories.

    list: Get all asset categories
    retrieve: Get a specific category
    create: Create a new category (admin only)
    update: Update a category (admin only)
    destroy: Delete a category (admin only)
    """
    queryset = AssetCategory.all_objects.all()
    serializer_class = AssetCategorySerializer
    permission_classes = [IsStaffOrAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'code', 'description']
    ordering_fields = ['name', 'code', 'created_at']
    ordering = ['name']

    def get_permissions(self):
        write = self.action in ('create', 'update', 'partial_update', 'destroy')
        self.permission_classes = [IsSchoolAdmin] if write else [IsStaffOrAdmin]
        return super().get_permissions()

    def get_queryset(self):
        """Filter categories based on query parameters."""
        queryset = super().get_queryset()

        # Filter by active status
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        # Filter by category type
        category_type = self.request.query_params.get('category_type')
        if category_type:
            queryset = queryset.filter(category_type=category_type)

        return queryset


class AssetLocationViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'inventory'
    """
    ViewSet for managing asset locations.

    list: Get all locations
    retrieve: Get a specific location
    create: Create a new location (admin only)
    update: Update a location (admin only)
    destroy: Delete a location (admin only)
    """
    queryset = AssetLocation.all_objects.all()
    serializer_class = AssetLocationSerializer
    permission_classes = [IsStaffOrAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'building', 'room_number', 'description']
    ordering_fields = ['name', 'building', 'room_number', 'created_at']
    ordering = ['building', 'room_number']

    def get_permissions(self):
        write = self.action in ('create', 'update', 'partial_update', 'destroy')
        self.permission_classes = [IsSchoolAdmin] if write else [IsStaffOrAdmin]
        return super().get_permissions()

    def get_queryset(self):
        """Filter locations based on query parameters."""
        queryset = super().get_queryset()

        # Filter by active status
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        # Filter by location type
        location_type = self.request.query_params.get('location_type')
        if location_type:
            queryset = queryset.filter(location_type=location_type)

        # Filter by building
        building = self.request.query_params.get('building')
        if building:
            queryset = queryset.filter(building__icontains=building)

        return queryset


class AssetViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'inventory'
    """
    ViewSet for managing assets.

    list: Get all assets
    retrieve: Get a specific asset with full details
    create: Create a new asset
    update: Update an asset
    destroy: Delete an asset

    Custom actions:
    - transfer_asset: Transfer asset to new location/employee
    - dispose_asset: Mark asset as disposed
    - record_maintenance: Record maintenance for asset
    - update_depreciation: Recalculate depreciation for asset
    - bulk_update_depreciation: Update depreciation for all assets
    """
    queryset = Asset.all_objects.select_related(
        'category', 'location', 'assigned_to', 'created_by'
    ).prefetch_related('maintenance_records', 'transfers')
    permission_classes = [IsStaffOrAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['asset_code', 'name', 'serial_number', 'barcode', 'manufacturer', 'model_number']
    ordering_fields = ['asset_code', 'name', 'purchase_date', 'current_value', 'created_at']
    ordering = ['asset_code']
    admin_only_actions = ('dispose_asset', 'bulk_update_depreciation', 'update_depreciation', 'destroy')

    def get_permissions(self):
        if self.action in self.admin_only_actions:
            self.permission_classes = [IsSchoolAdmin]
        else:
            self.permission_classes = [IsStaffOrAdmin]
        return super().get_permissions()

    def get_serializer_class(self):
        """Use different serializers for list and detail views."""
        if self.action == 'list':
            return AssetListSerializer
        elif self.action == 'retrieve':
            return AssetDetailSerializer
        return AssetSerializer

    def get_queryset(self):
        """Filter assets based on query parameters."""
        queryset = super().get_queryset()

        # Filter by category
        category = self.request.query_params.get('category')
        if category:
            queryset = queryset.filter(category_id=category)

        # Filter by location
        location = self.request.query_params.get('location')
        if location:
            queryset = queryset.filter(location_id=location)

        # Filter by assigned employee
        assigned_to = self.request.query_params.get('assigned_to')
        if assigned_to:
            queryset = queryset.filter(assigned_to_id=assigned_to)

        # Filter by status
        asset_status = self.request.query_params.get('status')
        if asset_status:
            queryset = queryset.filter(status=asset_status)

        # Filter by condition
        condition = self.request.query_params.get('condition')
        if condition:
            queryset = queryset.filter(condition=condition)

        # Filter by warranty status
        under_warranty = self.request.query_params.get('under_warranty')
        if under_warranty is not None:
            today = date.today()
            if under_warranty.lower() == 'true':
                queryset = queryset.filter(warranty_expiry__gte=today)
            else:
                queryset = queryset.filter(
                    Q(warranty_expiry__lt=today) | Q(warranty_expiry__isnull=True)
                )

        # Filter by purchase date range
        purchase_date_from = self.request.query_params.get('purchase_date_from')
        if purchase_date_from:
            queryset = queryset.filter(purchase_date__gte=purchase_date_from)

        purchase_date_to = self.request.query_params.get('purchase_date_to')
        if purchase_date_to:
            queryset = queryset.filter(purchase_date__lte=purchase_date_to)

        return queryset

    def perform_create(self, serializer):
        """Set created_by and school on asset creation."""
        serializer.save(created_by=self.request.user, organization=require_organization(self.request))

    @action(detail=False, methods=['get'])
    def statistics(self, request):
        """
        Get asset statistics.
        Returns counts by status, condition, category, etc.
        """
        queryset = self.get_queryset()

        stats = {
            'total_assets': queryset.count(),
            'by_status': {},
            'by_condition': {},
            'by_category': {},
            'total_value': {
                'purchase_cost': queryset.aggregate(total=Sum('purchase_cost'))['total'] or 0,
                'current_value': queryset.aggregate(total=Sum('current_value'))['total'] or 0,
            },
            'warranty_status': {
                'under_warranty': queryset.filter(warranty_expiry__gte=date.today()).count(),
                'expired': queryset.filter(warranty_expiry__lt=date.today()).count(),
                'no_warranty': queryset.filter(warranty_expiry__isnull=True).count(),
            }
        }

        # Count by status
        status_counts = queryset.values('status').annotate(count=Count('id'))
        for item in status_counts:
            stats['by_status'][item['status']] = item['count']

        # Count by condition
        condition_counts = queryset.values('condition').annotate(count=Count('id'))
        for item in condition_counts:
            stats['by_condition'][item['condition']] = item['count']

        # Count by category
        category_counts = queryset.values('category__name').annotate(count=Count('id'))
        for item in category_counts:
            stats['by_category'][item['category__name']] = item['count']

        return Response(stats)

    @action(detail=True, methods=['post'])
    def transfer_asset(self, request, pk=None):
        """
        Transfer asset to a new location/employee.

        Request body:
        {
            "to_location": "uuid",
            "to_employee": "uuid" (optional),
            "transfer_date": "YYYY-MM-DD",
            "reason": "string"
        }
        """
        asset = self.get_object()

        # Create transfer record
        transfer_data = {
            'asset': asset.id,
            'from_location': asset.location.id if asset.location else None,
            'from_employee': asset.assigned_to.id if asset.assigned_to else None,
            'to_location': request.data.get('to_location'),
            'to_employee': request.data.get('to_employee'),
            'transfer_date': request.data.get('transfer_date', date.today()),
            'reason': request.data.get('reason'),
        }

        serializer = AssetTransferSerializer(data=transfer_data, context=self.get_serializer_context())
        if serializer.is_valid():
            transfer = serializer.save(created_by=request.user, status='pending')
            return Response({
                'message': 'Transfer initiated successfully',
                'transfer': AssetTransferSerializer(transfer, context=self.get_serializer_context()).data
            }, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'])
    def dispose_asset(self, request, pk=None):
        """
        Mark asset as disposed.

        Request body:
        {
            "disposal_date": "YYYY-MM-DD",
            "disposal_method": "string",
            "disposal_value": decimal (optional),
            "disposal_notes": "string" (optional)
        }
        """
        asset = self.get_object()

        if asset.status == 'disposed':
            return Response(
                {'error': 'Asset is already disposed'},
                status=status.HTTP_400_BAD_REQUEST
            )

        asset.disposal_date = request.data.get('disposal_date', date.today())
        asset.disposal_method = request.data.get('disposal_method', '')
        asset.disposal_value = request.data.get('disposal_value')
        asset.disposal_notes = request.data.get('disposal_notes', '')
        asset.status = 'disposed'
        asset.condition = 'disposed'
        asset.save()

        return Response({
            'message': 'Asset marked as disposed successfully',
            'asset': AssetSerializer(asset).data
        })

    @action(detail=True, methods=['post'])
    def record_maintenance(self, request, pk=None):
        """
        Record maintenance for an asset.

        Request body:
        {
            "maintenance_type": "string",
            "maintenance_date": "YYYY-MM-DD",
            "description": "string",
            "cost": decimal,
            "vendor_name": "string" (optional),
            "performed_by": "uuid" (optional),
            "next_maintenance_date": "YYYY-MM-DD" (optional)
        }
        """
        asset = self.get_object()

        maintenance_data = request.data.copy()
        maintenance_data['asset'] = asset.id

        serializer = AssetMaintenanceSerializer(data=maintenance_data, context=self.get_serializer_context())
        if serializer.is_valid():
            maintenance = serializer.save()

            # Update asset status if under maintenance
            if request.data.get('update_status') == 'under_maintenance':
                asset.status = 'under_maintenance'
                asset.save()

            return Response({
                'message': 'Maintenance recorded successfully',
                'maintenance': AssetMaintenanceSerializer(maintenance).data
            }, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'])
    def update_depreciation(self, request, pk=None):
        """
        Recalculate and update depreciation for this asset.
        """
        asset = self.get_object()
        old_value = asset.current_value
        asset.update_depreciation()

        return Response({
            'message': 'Depreciation updated successfully',
            'old_value': str(old_value),
            'new_value': str(asset.current_value),
            'depreciation': str(old_value - asset.current_value)
        })

    @action(detail=False, methods=['post'])
    def bulk_update_depreciation(self, request):
        """
        Update depreciation for all active assets.
        """
        assets = self.get_queryset().filter(status__in=['active', 'in_use', 'available'])
        updated_count = 0

        for asset in assets:
            asset.update_depreciation()
            updated_count += 1

        return Response({
            'message': f'Depreciation updated for {updated_count} assets',
            'count': updated_count
        })


class AssetMaintenanceViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'inventory'
    """
    ViewSet for managing asset maintenance records.
    """
    tenant_lookup = 'asset__organization'
    queryset = AssetMaintenance.objects.select_related(
        'asset', 'performed_by'
    ).all()
    serializer_class = AssetMaintenanceSerializer
    permission_classes = [IsStaffOrAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['asset__asset_code', 'asset__name', 'description', 'vendor_name']
    ordering_fields = ['maintenance_date', 'cost', 'created_at']
    ordering = ['-maintenance_date']

    def get_queryset(self):
        """Filter maintenance records based on query parameters."""
        queryset = super().get_queryset()

        # Filter by asset
        asset = self.request.query_params.get('asset')
        if asset:
            queryset = queryset.filter(asset_id=asset)

        # Filter by maintenance type
        maintenance_type = self.request.query_params.get('maintenance_type')
        if maintenance_type:
            queryset = queryset.filter(maintenance_type=maintenance_type)

        # Filter by date range
        date_from = self.request.query_params.get('date_from')
        if date_from:
            queryset = queryset.filter(maintenance_date__gte=date_from)

        date_to = self.request.query_params.get('date_to')
        if date_to:
            queryset = queryset.filter(maintenance_date__lte=date_to)

        # Filter by due maintenance
        due_maintenance = self.request.query_params.get('due_maintenance')
        if due_maintenance and due_maintenance.lower() == 'true':
            queryset = queryset.filter(next_maintenance_date__lte=date.today())

        return queryset


class AssetTransferViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'inventory'
    """
    ViewSet for managing asset transfers.

    Custom actions:
    - approve: Approve a pending transfer
    - complete: Complete a transfer and update asset location
    - cancel: Cancel a pending transfer
    """
    tenant_lookup = 'asset__organization'
    queryset = AssetTransfer.objects.select_related(
        'asset', 'from_location', 'to_location',
        'from_employee', 'to_employee', 'approved_by'
    ).all()
    serializer_class = AssetTransferSerializer
    permission_classes = [IsStaffOrAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['asset__asset_code', 'asset__name', 'reason']
    ordering_fields = ['transfer_date', 'created_at']
    ordering = ['-transfer_date']

    def get_permissions(self):
        if self.action in ('approve', 'destroy'):
            self.permission_classes = [IsSchoolAdmin]
        else:
            self.permission_classes = [IsStaffOrAdmin]
        return super().get_permissions()

    def get_queryset(self):
        """Filter transfers based on query parameters."""
        queryset = super().get_queryset()

        # Filter by asset
        asset = self.request.query_params.get('asset')
        if asset:
            queryset = queryset.filter(asset_id=asset)

        # Filter by status
        transfer_status = self.request.query_params.get('status')
        if transfer_status:
            queryset = queryset.filter(status=transfer_status)

        # Filter by location
        from_location = self.request.query_params.get('from_location')
        if from_location:
            queryset = queryset.filter(from_location_id=from_location)

        to_location = self.request.query_params.get('to_location')
        if to_location:
            queryset = queryset.filter(to_location_id=to_location)

        # Filter by date range
        date_from = self.request.query_params.get('date_from')
        if date_from:
            queryset = queryset.filter(transfer_date__gte=date_from)

        date_to = self.request.query_params.get('date_to')
        if date_to:
            queryset = queryset.filter(transfer_date__lte=date_to)

        return queryset

    def perform_create(self, serializer):
        """Set created_by on transfer creation (always starts pending)."""
        require_organization(self.request)
        serializer.save(created_by=self.request.user, status='pending')

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """Approve a pending transfer."""
        transfer = self.get_object()

        if transfer.status != 'pending':
            return Response(
                {'error': 'Only pending transfers can be approved'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get approver from employee profile
        try:
            approver = request.user.employee_profile
        except ObjectDoesNotExist:
            return Response(
                {'error': 'User does not have an employee profile'},
                status=status.HTTP_400_BAD_REQUEST
            )

        transfer.approved_by = approver
        transfer.approved_at = timezone.now()
        transfer.status = 'in_transit'
        transfer.save()

        return Response({
            'message': 'Transfer approved successfully',
            'transfer': AssetTransferSerializer(transfer).data
        })

    @action(detail=True, methods=['post'])
    def complete(self, request, pk=None):
        """Complete a transfer and update asset location."""
        transfer = self.get_object()

        try:
            transfer.complete_transfer(user=request.user)
            return Response({
                'message': 'Transfer completed successfully',
                'transfer': AssetTransferSerializer(transfer).data
            })
        except Exception as e:
            return Response(
                {'error': client_message(e, logger)},
                status=status.HTTP_400_BAD_REQUEST
            )

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Cancel a pending transfer."""
        transfer = self.get_object()

        if transfer.status not in ['pending', 'in_transit']:
            return Response(
                {'error': 'Only pending or in-transit transfers can be cancelled'},
                status=status.HTTP_400_BAD_REQUEST
            )

        transfer.status = 'cancelled'
        transfer.save()

        return Response({
            'message': 'Transfer cancelled successfully',
            'transfer': AssetTransferSerializer(transfer).data
        })
