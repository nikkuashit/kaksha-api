"""
Visitor Management Admin Configuration
"""

from django.contrib import admin
from django.utils.html import format_html
from .models import VisitorPurpose, Visitor, VisitorPass, VisitorFeedback


@admin.register(VisitorPurpose)
class VisitorPurposeAdmin(admin.ModelAdmin):
    """Admin interface for visitor purposes."""
    list_display = ['name', 'category', 'requires_approval', 'color_display', 'is_active', 'display_order']
    list_filter = ['category', 'requires_approval', 'is_active']
    search_fields = ['name', 'description']
    ordering = ['display_order', 'name']

    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'category', 'description')
        }),
        ('Settings', {
            'fields': ('requires_approval', 'color', 'is_active', 'display_order')
        }),
    )

    def color_display(self, obj):
        """Display color as a colored box."""
        return format_html(
            '<span style="background-color: {}; padding: 5px 15px; border-radius: 3px; color: white;">{}</span>',
            obj.color,
            obj.color
        )
    color_display.short_description = 'Color'


@admin.register(Visitor)
class VisitorAdmin(admin.ModelAdmin):
    """Admin interface for visitors."""
    list_display = ['name', 'phone', 'company', 'id_proof_type', 'total_visits', 'is_blacklisted', 'is_whitelisted', 'created_at']
    list_filter = ['id_proof_type', 'is_blacklisted', 'is_whitelisted', 'gender', 'created_at']
    search_fields = ['name', 'phone', 'email', 'company', 'id_proof_number']
    readonly_fields = ['created_at', 'updated_at', 'total_visits']

    fieldsets = (
        ('Personal Information', {
            'fields': ('name', 'phone', 'email', 'gender', 'company', 'address', 'photo')
        }),
        ('ID Proof', {
            'fields': ('id_proof_type', 'id_proof_number', 'id_proof_document')
        }),
        ('Access Control', {
            'fields': ('is_blacklisted', 'blacklist_reason', 'is_whitelisted')
        }),
        ('Additional Information', {
            'fields': ('notes', 'total_visits')
        }),
        ('Audit', {
            'fields': ('created_at', 'updated_at', 'created_by'),
            'classes': ('collapse',)
        }),
    )


@admin.register(VisitorPass)
class VisitorPassAdmin(admin.ModelAdmin):
    """Admin interface for visitor passes."""
    list_display = [
        'pass_number', 'visitor_name', 'purpose_name', 'host_name',
        'status_badge', 'check_in_time', 'check_out_time', 'duration_display'
    ]
    list_filter = ['status', 'is_pre_registered', 'requires_approval', 'purpose', 'created_at']
    search_fields = [
        'pass_number', 'visitor__name', 'visitor__phone',
        'purpose__name', 'host__user__first_name', 'host__user__last_name'
    ]
    readonly_fields = [
        'pass_number', 'duration', 'duration_display', 'is_currently_inside',
        'created_at', 'updated_at'
    ]
    date_hierarchy = 'created_at'

    fieldsets = (
        ('Pass Information', {
            'fields': ('pass_number', 'visitor', 'status')
        }),
        ('Visit Details', {
            'fields': ('purpose', 'purpose_details', 'host', 'host_notified', 'host_notification_time')
        }),
        ('Pre-Registration', {
            'fields': ('is_pre_registered', 'expected_date', 'expected_time'),
            'classes': ('collapse',)
        }),
        ('Check-In', {
            'fields': ('check_in_time', 'check_in_by', 'check_in_photo')
        }),
        ('Check-Out', {
            'fields': ('check_out_time', 'check_out_by', 'duration', 'duration_display')
        }),
        ('Additional Information', {
            'fields': ('items_brought_in', 'items_taken_out', 'vehicle_number', 'vehicle_type', 'remarks'),
            'classes': ('collapse',)
        }),
        ('Approval', {
            'fields': ('requires_approval', 'approved_by', 'approved_at', 'approval_notes'),
            'classes': ('collapse',)
        }),
        ('Denial', {
            'fields': ('denied_reason',),
            'classes': ('collapse',)
        }),
        ('Audit', {
            'fields': ('created_at', 'updated_at', 'created_by'),
            'classes': ('collapse',)
        }),
    )

    def visitor_name(self, obj):
        """Display visitor name."""
        return obj.visitor.name
    visitor_name.short_description = 'Visitor'

    def purpose_name(self, obj):
        """Display purpose name."""
        return obj.purpose.name
    purpose_name.short_description = 'Purpose'

    def host_name(self, obj):
        """Display host name."""
        if obj.host:
            return obj.host.user.get_full_name()
        return '-'
    host_name.short_description = 'Host'

    def status_badge(self, obj):
        """Display status as a colored badge."""
        colors = {
            'expected': '#FFA500',
            'checked_in': '#4CAF50',
            'checked_out': '#2196F3',
            'cancelled': '#9E9E9E',
            'expired': '#FF9800',
            'denied': '#F44336',
        }
        color = colors.get(obj.status, '#9E9E9E')
        return format_html(
            '<span style="background-color: {}; padding: 5px 10px; border-radius: 3px; color: white; font-weight: bold;">{}</span>',
            color,
            obj.get_status_display()
        )
    status_badge.short_description = 'Status'


@admin.register(VisitorFeedback)
class VisitorFeedbackAdmin(admin.ModelAdmin):
    """Admin interface for visitor feedback."""
    list_display = [
        'visitor_pass_number', 'overall_rating_stars', 'security_rating_stars',
        'hospitality_rating_stars', 'created_at'
    ]
    list_filter = ['overall_rating', 'security_rating', 'hospitality_rating', 'created_at']
    search_fields = ['visitor_pass__pass_number', 'comments', 'suggestions']
    readonly_fields = ['created_at', 'updated_at']

    fieldsets = (
        ('Pass Information', {
            'fields': ('visitor_pass',)
        }),
        ('Ratings', {
            'fields': ('overall_rating', 'security_rating', 'hospitality_rating')
        }),
        ('Comments', {
            'fields': ('comments', 'suggestions')
        }),
        ('Audit', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def visitor_pass_number(self, obj):
        """Display visitor pass number."""
        return obj.visitor_pass.pass_number
    visitor_pass_number.short_description = 'Pass Number'

    def overall_rating_stars(self, obj):
        """Display overall rating as stars."""
        return '⭐' * obj.overall_rating
    overall_rating_stars.short_description = 'Overall'

    def security_rating_stars(self, obj):
        """Display security rating as stars."""
        if obj.security_rating:
            return '⭐' * obj.security_rating
        return '-'
    security_rating_stars.short_description = 'Security'

    def hospitality_rating_stars(self, obj):
        """Display hospitality rating as stars."""
        if obj.hospitality_rating:
            return '⭐' * obj.hospitality_rating
        return '-'
    hospitality_rating_stars.short_description = 'Hospitality'
