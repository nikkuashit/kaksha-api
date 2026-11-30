from django.contrib import admin
from .models import AssetCategory, AssetLocation, Asset, AssetMaintenance, AssetTransfer


@admin.register(AssetCategory)
class AssetCategoryAdmin(admin.ModelAdmin):
    list_display = ['code', 'name', 'category_type', 'depreciation_rate', 'useful_life_years', 'is_active']
    list_filter = ['category_type', 'is_active']
    search_fields = ['name', 'code', 'description']
    ordering = ['name']


@admin.register(AssetLocation)
class AssetLocationAdmin(admin.ModelAdmin):
    list_display = ['name', 'building', 'room_number', 'location_type', 'is_active']
    list_filter = ['location_type', 'is_active', 'building']
    search_fields = ['name', 'building', 'room_number']
    ordering = ['building', 'room_number']


@admin.register(Asset)
class AssetAdmin(admin.ModelAdmin):
    list_display = [
        'asset_code', 'name', 'category', 'status', 'condition',
        'location', 'assigned_to', 'purchase_date', 'current_value'
    ]
    list_filter = ['status', 'condition', 'category', 'location']
    search_fields = ['asset_code', 'name', 'serial_number', 'barcode']
    ordering = ['asset_code']
    readonly_fields = ['created_at', 'updated_at', 'created_by']

    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'category', 'asset_code', 'serial_number', 'barcode')
        }),
        ('Purchase Details', {
            'fields': ('purchase_date', 'purchase_cost', 'vendor_name', 'invoice_number')
        }),
        ('Current Status', {
            'fields': ('status', 'condition', 'current_value', 'salvage_value')
        }),
        ('Location & Assignment', {
            'fields': ('location', 'assigned_to')
        }),
        ('Warranty & Insurance', {
            'fields': ('warranty_expiry', 'insurance_policy_number', 'insurance_expiry')
        }),
        ('Additional Information', {
            'fields': ('manufacturer', 'model_number', 'specifications', 'notes', 'photo'),
            'classes': ('collapse',)
        }),
        ('Disposal Information', {
            'fields': ('disposal_date', 'disposal_method', 'disposal_value', 'disposal_notes'),
            'classes': ('collapse',)
        }),
        ('Audit Information', {
            'fields': ('created_at', 'updated_at', 'created_by'),
            'classes': ('collapse',)
        }),
    )


@admin.register(AssetMaintenance)
class AssetMaintenanceAdmin(admin.ModelAdmin):
    list_display = [
        'asset', 'maintenance_type', 'maintenance_date',
        'cost', 'performed_by', 'next_maintenance_date'
    ]
    list_filter = ['maintenance_type', 'maintenance_date']
    search_fields = ['asset__asset_code', 'asset__name', 'description']
    ordering = ['-maintenance_date']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(AssetTransfer)
class AssetTransferAdmin(admin.ModelAdmin):
    list_display = [
        'asset', 'from_location', 'to_location',
        'transfer_date', 'status', 'approved_by'
    ]
    list_filter = ['status', 'transfer_date']
    search_fields = ['asset__asset_code', 'asset__name', 'reason']
    ordering = ['-transfer_date']
    readonly_fields = ['created_at', 'updated_at', 'created_by', 'approved_at', 'completed_at']
