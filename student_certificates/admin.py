"""
Certificate Admin Configuration

Admin interface for managing certificate templates, requests, and issued certificates.
"""

from django.contrib import admin
from .models import (
    CertificateTemplate,
    CertificateRequest,
    Certificate,
    CertificateVerificationLog,
)


@admin.register(CertificateTemplate)
class CertificateTemplateAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'certificate_type', 'is_active',
        'validity_days', 'created_at'
    ]
    list_filter = ['certificate_type', 'is_active', 'created_at']
    search_fields = ['name', 'certificate_type']
    readonly_fields = ['created_at', 'updated_at']
    fieldsets = (
        (None, {
            'fields': ('name', 'certificate_type', 'is_active')
        }),
        ('Template Content', {
            'fields': ('header_text', 'body_template', 'footer_text'),
            'classes': ('collapse',)
        }),
        ('Styling & Branding', {
            'fields': (
                'style_config', 'include_school_logo',
                'include_school_seal', 'include_qr_code', 'signature_lines'
            ),
            'classes': ('collapse',)
        }),
        ('Numbering & Validity', {
            'fields': ('number_prefix', 'number_format', 'validity_days')
        }),
        ('Metadata', {
            'fields': ('created_by', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(CertificateRequest)
class CertificateRequestAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'student', 'template', 'status',
        'requested_by', 'requested_at'
    ]
    list_filter = ['status', 'template__certificate_type', 'requested_at']
    search_fields = [
        'student__first_name', 'student__last_name',
        'student__admission_number', 'purpose'
    ]
    readonly_fields = [
        'requested_at', 'approved_at', 'updated_at'
    ]
    raw_id_fields = ['student', 'certificate']
    fieldsets = (
        (None, {
            'fields': ('student', 'template', 'purpose', 'additional_info')
        }),
        ('Status & Workflow', {
            'fields': (
                'status', 'requested_by', 'requested_at',
                'approved_by', 'approved_at', 'rejection_reason'
            )
        }),
        ('Issued Certificate', {
            'fields': ('certificate',),
            'classes': ('collapse',)
        }),
    )


@admin.register(Certificate)
class CertificateAdmin(admin.ModelAdmin):
    list_display = [
        'certificate_number', 'student', 'template',
        'issued_date', 'is_valid', 'verification_count'
    ]
    list_filter = [
        'is_valid', 'template__certificate_type',
        'issued_date', 'created_at'
    ]
    search_fields = [
        'certificate_number', 'verification_code',
        'student__first_name', 'student__last_name',
        'student__admission_number'
    ]
    readonly_fields = [
        'certificate_number', 'verification_code', 'qr_code_image',
        'verification_count', 'last_verified_at',
        'created_at', 'updated_at'
    ]
    raw_id_fields = ['student']
    fieldsets = (
        ('Certificate Identity', {
            'fields': ('certificate_number', 'verification_code')
        }),
        ('Details', {
            'fields': ('student', 'template', 'content_data', 'rendered_content')
        }),
        ('Files', {
            'fields': ('pdf_file', 'qr_code_image'),
            'classes': ('collapse',)
        }),
        ('Validity', {
            'fields': ('issued_date', 'valid_until', 'is_valid')
        }),
        ('Revocation', {
            'fields': (
                'revoked_at', 'revoked_by', 'revocation_reason'
            ),
            'classes': ('collapse',)
        }),
        ('Audit', {
            'fields': (
                'issued_by', 'verification_count', 'last_verified_at',
                'created_at', 'updated_at'
            ),
            'classes': ('collapse',)
        }),
    )

    def has_delete_permission(self, request, obj=None):
        # Certificates should be revoked, not deleted
        return request.user.is_superuser


@admin.register(CertificateVerificationLog)
class CertificateVerificationLogAdmin(admin.ModelAdmin):
    list_display = [
        'certificate', 'verified_at', 'verification_result',
        'ip_address', 'verified_by_user'
    ]
    list_filter = ['verification_result', 'verified_at']
    search_fields = [
        'certificate__certificate_number',
        'ip_address', 'failure_reason'
    ]
    readonly_fields = [
        'certificate', 'verified_at', 'ip_address',
        'user_agent', 'verified_by_user',
        'verification_result', 'failure_reason'
    ]

    def has_add_permission(self, request):
        return False  # Logs are system-generated only

    def has_change_permission(self, request, obj=None):
        return False  # Logs are immutable

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser
