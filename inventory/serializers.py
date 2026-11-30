"""
Serializers for Inventory App
"""

from rest_framework import serializers
from .models import (
    AssetCategory,
    AssetLocation,
    Asset,
    AssetMaintenance,
    AssetTransfer
)
from hr.models import EmployeeProfile
from tenants.mixins import ensure_same_organization
from visitors.validators import image_upload_validator, document_upload_validator

EMP_ORG = 'user.profile.organization_id'


def _request(serializer):
    return serializer.context.get('request')


def _unique_in_org(serializer, model, field, value, label):
    """Uniqueness of `field` inside the request's school (excluding this instance)."""
    request = _request(serializer)
    organization = getattr(request, 'organization', None)
    if not value or organization is None:
        return value
    qs = model.all_objects.filter(organization=organization, **{field: value})
    if serializer.instance is not None:
        qs = qs.exclude(pk=serializer.instance.pk)
    if qs.exists():
        raise serializers.ValidationError(f'{label} already exists.')
    return value


class AssetCategorySerializer(serializers.ModelSerializer):
    """Serializer for AssetCategory model."""
    asset_count = serializers.SerializerMethodField()

    class Meta:
        model = AssetCategory
        fields = [
            'id', 'name', 'code', 'category_type', 'description',
            'depreciation_rate', 'useful_life_years', 'is_active',
            'created_at', 'updated_at', 'asset_count'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_asset_count(self, obj):
        """Get count of assets in this category."""
        return obj.assets.filter(status__in=['active', 'in_use', 'available']).count()

    def validate_name(self, value):
        return _unique_in_org(self, AssetCategory, 'name', value, 'A category with this name')

    def validate_code(self, value):
        return _unique_in_org(self, AssetCategory, 'code', value, 'A category with this code')


class AssetLocationSerializer(serializers.ModelSerializer):
    """Serializer for AssetLocation model."""
    asset_count = serializers.SerializerMethodField()
    full_location_name = serializers.CharField(source='full_location', read_only=True)

    class Meta:
        model = AssetLocation
        fields = [
            'id', 'name', 'building', 'room_number', 'floor', 'location_type',
            'capacity', 'area_sqft', 'description', 'is_active',
            'full_location_name', 'asset_count',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'full_location_name']

    def get_asset_count(self, obj):
        """Get count of assets at this location."""
        return obj.assets.filter(status__in=['active', 'in_use', 'available']).count()


class EmployeeMinimalSerializer(serializers.ModelSerializer):
    """Minimal serializer for EmployeeProfile (for nested use)."""
    full_name = serializers.CharField(read_only=True)
    employee_code = serializers.CharField(read_only=True)

    class Meta:
        model = EmployeeProfile
        fields = ['id', 'full_name', 'employee_code']


class AssetListSerializer(serializers.ModelSerializer):
    """Serializer for Asset list view (lighter payload)."""
    category_name = serializers.CharField(source='category.name', read_only=True)
    location_name = serializers.CharField(source='location.full_location', read_only=True)
    assigned_to_name = serializers.CharField(source='assigned_to.full_name', read_only=True)
    is_under_warranty = serializers.BooleanField(read_only=True)
    age_years = serializers.FloatField(read_only=True)

    class Meta:
        model = Asset
        fields = [
            'id', 'asset_code', 'name', 'category', 'category_name',
            'purchase_date', 'purchase_cost', 'current_value',
            'condition', 'status', 'location', 'location_name',
            'assigned_to', 'assigned_to_name', 'warranty_expiry',
            'is_under_warranty', 'age_years', 'photo'
        ]


class AssetSerializer(serializers.ModelSerializer):
    """Full serializer for Asset model."""
    category_details = AssetCategorySerializer(source='category', read_only=True)
    location_details = AssetLocationSerializer(source='location', read_only=True)
    assigned_to_details = EmployeeMinimalSerializer(source='assigned_to', read_only=True)

    # Computed fields
    is_under_warranty = serializers.BooleanField(read_only=True)
    age_years = serializers.FloatField(read_only=True)
    depreciation_percentage = serializers.DecimalField(
        max_digits=5, decimal_places=2, read_only=True
    )

    # Counts
    maintenance_count = serializers.SerializerMethodField()
    transfer_count = serializers.SerializerMethodField()

    class Meta:
        model = Asset
        fields = [
            'id', 'name', 'category', 'category_details',
            'asset_code', 'serial_number', 'barcode',
            'purchase_date', 'purchase_cost', 'vendor_name', 'invoice_number',
            'current_value', 'salvage_value', 'depreciation_percentage',
            'condition', 'status',
            'location', 'location_details', 'assigned_to', 'assigned_to_details',
            'warranty_expiry', 'insurance_policy_number', 'insurance_expiry',
            'is_under_warranty', 'age_years',
            'manufacturer', 'model_number', 'specifications', 'notes',
            'photo',
            'disposal_date', 'disposal_method', 'disposal_value', 'disposal_notes',
            'maintenance_count', 'transfer_count',
            'created_at', 'updated_at', 'created_by'
        ]
        read_only_fields = [
            'id', 'created_at', 'updated_at', 'created_by',
            'is_under_warranty', 'age_years', 'depreciation_percentage'
        ]

    def get_maintenance_count(self, obj):
        """Get count of maintenance records."""
        return obj.maintenance_records.count()

    def get_transfer_count(self, obj):
        """Get count of transfer records."""
        return obj.transfers.count()

    def validate_asset_code(self, value):
        return _unique_in_org(self, Asset, 'asset_code', value, 'An asset with this code')

    def validate_barcode(self, value):
        return _unique_in_org(self, Asset, 'barcode', value, 'An asset with this barcode')

    def validate_photo(self, value):
        return image_upload_validator(value)

    def validate(self, data):
        """Validate asset data."""
        request = _request(self)
        if request is not None:
            ensure_same_organization(request, data.get('category'), data.get('location'))
            ensure_same_organization(request, data.get('assigned_to'), attr=EMP_ORG)
        purchase_date = data.get('purchase_date')
        disposal_date = data.get('disposal_date')
        warranty_expiry = data.get('warranty_expiry')
        salvage_value = data.get('salvage_value')
        purchase_cost = data.get('purchase_cost')

        if disposal_date and purchase_date and disposal_date < purchase_date:
            raise serializers.ValidationError({
                'disposal_date': 'Disposal date cannot be before purchase date.'
            })

        if warranty_expiry and purchase_date and warranty_expiry < purchase_date:
            raise serializers.ValidationError({
                'warranty_expiry': 'Warranty expiry cannot be before purchase date.'
            })

        if salvage_value and purchase_cost and salvage_value > purchase_cost:
            raise serializers.ValidationError({
                'salvage_value': 'Salvage value cannot exceed purchase cost.'
            })

        return data


class AssetMaintenanceSerializer(serializers.ModelSerializer):
    """Serializer for AssetMaintenance model."""
    asset_code = serializers.CharField(source='asset.asset_code', read_only=True)
    asset_name = serializers.CharField(source='asset.name', read_only=True)
    performed_by_name = serializers.CharField(source='performed_by.full_name', read_only=True)
    is_scheduled_maintenance_due = serializers.BooleanField(read_only=True)

    class Meta:
        model = AssetMaintenance
        fields = [
            'id', 'asset', 'asset_code', 'asset_name',
            'maintenance_type', 'maintenance_date', 'description',
            'cost', 'vendor_name', 'invoice_number',
            'performed_by', 'performed_by_name',
            'next_maintenance_date', 'is_scheduled_maintenance_due',
            'document', 'notes',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_document(self, value):
        return document_upload_validator(value)

    def validate(self, data):
        request = _request(self)
        if request is not None:
            ensure_same_organization(request, data.get('asset'))
            ensure_same_organization(request, data.get('performed_by'), attr=EMP_ORG)
        return data


class AssetTransferSerializer(serializers.ModelSerializer):
    """Serializer for AssetTransfer model."""
    asset_code = serializers.CharField(source='asset.asset_code', read_only=True)
    asset_name = serializers.CharField(source='asset.name', read_only=True)
    from_location_name = serializers.CharField(source='from_location.full_location', read_only=True)
    to_location_name = serializers.CharField(source='to_location.full_location', read_only=True)
    from_employee_name = serializers.CharField(source='from_employee.full_name', read_only=True)
    to_employee_name = serializers.CharField(source='to_employee.full_name', read_only=True)
    approved_by_name = serializers.CharField(source='approved_by.full_name', read_only=True)

    class Meta:
        model = AssetTransfer
        fields = [
            'id', 'asset', 'asset_code', 'asset_name',
            'from_location', 'from_location_name', 'to_location', 'to_location_name',
            'from_employee', 'from_employee_name', 'to_employee', 'to_employee_name',
            'transfer_date', 'reason', 'status',
            'approved_by', 'approved_by_name', 'approved_at',
            'completed_by', 'completed_at',
            'notes', 'created_by', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'created_at', 'updated_at', 'created_by',
            'approved_at', 'completed_at', 'completed_by',
            'status', 'approved_by'
        ]

    def validate(self, data):
        """Validate transfer data."""
        from_location = data.get('from_location')
        to_location = data.get('to_location')
        request = _request(self)
        if request is not None:
            ensure_same_organization(request, data.get('asset'), from_location, to_location)
            ensure_same_organization(
                request, data.get('from_employee'), data.get('to_employee'), data.get('approved_by'), attr=EMP_ORG
            )

        if from_location and to_location and from_location == to_location:
            raise serializers.ValidationError({
                'to_location': 'Transfer destination must be different from source location.'
            })

        return data


class AssetDetailSerializer(AssetSerializer):
    """Extended serializer with maintenance and transfer history."""
    maintenance_records = AssetMaintenanceSerializer(many=True, read_only=True)
    transfers = AssetTransferSerializer(many=True, read_only=True)

    class Meta(AssetSerializer.Meta):
        fields = AssetSerializer.Meta.fields + ['maintenance_records', 'transfers']
