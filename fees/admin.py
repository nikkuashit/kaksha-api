"""
Fee Management Admin Configuration
"""

from django.contrib import admin
from .models import (
    FeeType,
    FeeStructure,
    FeeDiscount,
    StudentFee,
    FeePayment,
)


@admin.register(FeeType)
class FeeTypeAdmin(admin.ModelAdmin):
    """Admin interface for FeeType model."""

    list_display = ['name', 'code', 'is_recurring', 'frequency', 'is_active']
    list_filter = ['is_recurring', 'frequency', 'is_active']
    search_fields = ['name', 'code', 'description']
    ordering = ['name']
    list_editable = ['is_active']


@admin.register(FeeStructure)
class FeeStructureAdmin(admin.ModelAdmin):
    """Admin interface for FeeStructure model."""

    list_display = [
        'fee_type', 'academic_year', 'grade',
        'amount', 'due_day', 'late_fee_per_day', 'is_active'
    ]
    list_filter = ['academic_year', 'grade', 'fee_type', 'is_active']
    search_fields = ['fee_type__name', 'grade__name']
    ordering = ['-academic_year__start_date', 'grade', 'fee_type']
    raw_id_fields = ['academic_year', 'grade', 'fee_type']
    fieldsets = (
        (None, {
            'fields': ('fee_type', 'academic_year', 'grade')
        }),
        ('Fee Details', {
            'fields': ('amount', 'due_day', 'description', 'frequency', 'is_refundable')
        }),
        ('Late Fee Configuration', {
            'fields': ('late_fee_type', 'late_fee_per_day', 'grace_days', 'max_late_fee')
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
    )


@admin.register(FeeDiscount)
class FeeDiscountAdmin(admin.ModelAdmin):
    """Admin interface for FeeDiscount model."""

    list_display = [
        'name', 'discount_type', 'value', 'criteria', 'is_active'
    ]
    list_filter = ['discount_type', 'criteria', 'is_active']
    search_fields = ['name', 'description']
    filter_horizontal = ['applicable_fee_types']
    ordering = ['name']
    fieldsets = (
        (None, {
            'fields': ('name', 'code', 'description', 'criteria')
        }),
        ('Discount Configuration', {
            'fields': ('discount_type', 'value', 'max_amount', 'is_combinable')
        }),
        ('Applicability', {
            'fields': ('applicable_fee_types', 'academic_year', 'valid_from', 'valid_to')
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
    )


@admin.register(StudentFee)
class StudentFeeAdmin(admin.ModelAdmin):
    """Admin interface for StudentFee model."""

    list_display = [
        'student', 'fee_structure', 'amount', 'discount',
        'final_amount', 'paid_amount', 'balance', 'status', 'due_date'
    ]
    list_filter = ['status', 'academic_year', 'fee_structure__fee_type']
    search_fields = ['student__first_name', 'student__last_name', 'student__admission_number']
    raw_id_fields = ['student', 'fee_structure', 'academic_year']
    ordering = ['-due_date']
    date_hierarchy = 'due_date'
    readonly_fields = ['balance', 'created_at', 'updated_at']
    fieldsets = (
        ('Student & Fee Information', {
            'fields': ('student', 'fee_structure', 'academic_year', 'due_date')
        }),
        ('Amount Details', {
            'fields': (
                'amount', 'discount', 'final_amount', 'paid_amount', 'balance'
            )
        }),
        ('Status', {
            'fields': ('status',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(FeePayment)
class FeePaymentAdmin(admin.ModelAdmin):
    """Admin interface for FeePayment model."""

    list_display = [
        'receipt_number', 'student_fee', 'amount', 'payment_method',
        'payment_date', 'created_by'
    ]
    list_filter = ['payment_method', 'payment_date']
    search_fields = [
        'receipt_number', 'transaction_id',
        'student_fee__student__first_name', 'student_fee__student__last_name'
    ]
    raw_id_fields = ['student_fee', 'created_by']
    ordering = ['-payment_date', '-created_at']
    date_hierarchy = 'payment_date'
    readonly_fields = ['receipt_number', 'created_at']
    fieldsets = (
        ('Payment Information', {
            'fields': ('student_fee', 'amount', 'payment_method', 'payment_date')
        }),
        ('Transaction Details', {
            'fields': ('transaction_id',)
        }),
        ('Receipt & Creator', {
            'fields': ('receipt_number', 'created_by')
        }),
        ('Additional Information', {
            'fields': ('remarks',)
        }),
        ('Timestamp', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )
