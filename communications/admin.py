"""
Django Admin for Communications App

Admin configurations for all communication models including PTM system.
"""

from django.contrib import admin
from .models import (
    Announcement, Circular, Message, SMSLog, EmailLog,
    PTMEvent, PTMSlot, PTMBooking
)


# ==============================================================================
# ANNOUNCEMENT ADMIN
# ==============================================================================

@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    list_display = [
        'title', 'announcement_type', 'priority', 'target_audience',
        'is_published', 'publish_date', 'expiry_date', 'created_by', 'created_at'
    ]
    list_filter = [
        'announcement_type', 'priority', 'target_audience', 'is_published', 'created_at'
    ]
    search_fields = ['title', 'content']
    readonly_fields = ['created_at', 'updated_at', 'created_by']
    date_hierarchy = 'publish_date'
    filter_horizontal = ['target_grades']

    fieldsets = (
        ('Basic Information', {
            'fields': ('title', 'content', 'announcement_type', 'priority')
        }),
        ('Target Audience', {
            'fields': ('target_audience', 'target_grades')
        }),
        ('Attachments', {
            'fields': ('attachments',)
        }),
        ('Publishing', {
            'fields': ('is_published', 'publish_date', 'expiry_date')
        }),
        ('Metadata', {
            'fields': ('created_by', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def save_model(self, request, obj, form, change):
        """Set created_by to current user if creating"""
        if not change:  # Creating new object
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


# ==============================================================================
# CIRCULAR ADMIN
# ==============================================================================

@admin.register(Circular)
class CircularAdmin(admin.ModelAdmin):
    list_display = [
        'circular_number', 'title', 'category', 'target_audience',
        'is_published', 'publish_date', 'created_by', 'created_at'
    ]
    list_filter = ['category', 'target_audience', 'is_published', 'created_at']
    search_fields = ['title', 'content', 'circular_number']
    readonly_fields = ['circular_number', 'created_at', 'updated_at', 'created_by']
    date_hierarchy = 'publish_date'

    fieldsets = (
        ('Basic Information', {
            'fields': ('title', 'content', 'category', 'circular_number')
        }),
        ('Target Audience', {
            'fields': ('target_audience',)
        }),
        ('Attachment', {
            'fields': ('pdf_attachment',)
        }),
        ('Publishing', {
            'fields': ('is_published', 'publish_date')
        }),
        ('Metadata', {
            'fields': ('created_by', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def save_model(self, request, obj, form, change):
        """Set created_by to current user if creating"""
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


# ==============================================================================
# MESSAGE ADMIN
# ==============================================================================

@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = [
        'subject', 'sender', 'recipient', 'is_read', 'read_at', 'created_at'
    ]
    list_filter = ['is_read', 'created_at']
    search_fields = ['subject', 'content', 'sender__username', 'recipient__username']
    readonly_fields = ['created_at', 'updated_at', 'read_at']
    date_hierarchy = 'created_at'
    raw_id_fields = ['sender', 'recipient', 'parent_message']

    fieldsets = (
        ('Message Details', {
            'fields': ('sender', 'recipient', 'subject', 'content')
        }),
        ('Threading', {
            'fields': ('parent_message',)
        }),
        ('Status', {
            'fields': ('is_read', 'read_at')
        }),
        ('Metadata', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


# ==============================================================================
# SMS LOG ADMIN
# ==============================================================================

@admin.register(SMSLog)
class SMSLogAdmin(admin.ModelAdmin):
    list_display = [
        'recipient_phone', 'status', 'sent_at', 'template_used', 'created_at'
    ]
    list_filter = ['status', 'created_at', 'sent_at']
    search_fields = ['recipient_phone', 'message', 'template_used']
    readonly_fields = ['created_at', 'updated_at', 'sent_at']
    date_hierarchy = 'created_at'

    fieldsets = (
        ('Recipient & Message', {
            'fields': ('recipient_phone', 'message')
        }),
        ('Status', {
            'fields': ('status', 'sent_at')
        }),
        ('Provider Details', {
            'fields': ('provider_response', 'template_used')
        }),
        ('Metadata', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


# ==============================================================================
# EMAIL LOG ADMIN
# ==============================================================================

@admin.register(EmailLog)
class EmailLogAdmin(admin.ModelAdmin):
    list_display = [
        'recipient_email', 'subject', 'status', 'sent_at',
        'opened_at', 'clicked_at', 'created_at'
    ]
    list_filter = ['status', 'created_at', 'sent_at']
    search_fields = ['recipient_email', 'subject', 'body', 'template_used']
    readonly_fields = ['created_at', 'updated_at', 'sent_at', 'opened_at', 'clicked_at']
    date_hierarchy = 'created_at'

    fieldsets = (
        ('Recipient & Content', {
            'fields': ('recipient_email', 'subject', 'body')
        }),
        ('Status', {
            'fields': ('status', 'sent_at', 'opened_at', 'clicked_at')
        }),
        ('Provider Details', {
            'fields': ('provider_response', 'template_used')
        }),
        ('Metadata', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


# ==============================================================================
# PTM EVENT ADMIN
# ==============================================================================

@admin.register(PTMEvent)
class PTMEventAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'date', 'start_time', 'end_time', 'slot_duration_minutes',
        'is_virtual', 'is_active', 'created_by', 'created_at'
    ]
    list_filter = ['is_virtual', 'is_active', 'date', 'created_at']
    search_fields = ['name', 'description']
    readonly_fields = ['created_at', 'updated_at', 'created_by']
    date_hierarchy = 'date'

    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'description')
        }),
        ('Schedule', {
            'fields': ('date', 'start_time', 'end_time', 'slot_duration_minutes')
        }),
        ('Virtual Meeting', {
            'fields': ('is_virtual', 'meeting_link')
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
        ('Metadata', {
            'fields': ('created_by', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def save_model(self, request, obj, form, change):
        """Set created_by to current user if creating"""
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


# ==============================================================================
# PTM SLOT ADMIN
# ==============================================================================

@admin.register(PTMSlot)
class PTMSlotAdmin(admin.ModelAdmin):
    list_display = [
        'event', 'teacher', 'start_time', 'end_time', 'is_available', 'created_at'
    ]
    list_filter = ['is_available', 'event', 'created_at']
    search_fields = ['teacher__username', 'teacher__first_name', 'teacher__last_name', 'event__name']
    readonly_fields = ['created_at', 'updated_at']
    date_hierarchy = 'created_at'
    raw_id_fields = ['event', 'teacher']

    fieldsets = (
        ('Event & Teacher', {
            'fields': ('event', 'teacher')
        }),
        ('Time Slot', {
            'fields': ('start_time', 'end_time', 'is_available')
        }),
        ('Virtual Meeting', {
            'fields': ('meeting_link',)
        }),
        ('Metadata', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


# ==============================================================================
# PTM BOOKING ADMIN
# ==============================================================================

@admin.register(PTMBooking)
class PTMBookingAdmin(admin.ModelAdmin):
    list_display = [
        'slot', 'parent', 'student', 'status', 'parent_attended',
        'reminder_sent', 'created_at'
    ]
    list_filter = ['status', 'parent_attended', 'reminder_sent', 'created_at']
    search_fields = [
        'parent__username', 'student__first_name', 'student__last_name',
        'slot__teacher__username', 'slot__event__name'
    ]
    readonly_fields = [
        'created_at', 'updated_at', 'attendance_marked_at',
        'attendance_marked_by', 'reminder_sent_at'
    ]
    date_hierarchy = 'created_at'
    raw_id_fields = ['slot', 'parent', 'student', 'attendance_marked_by']

    fieldsets = (
        ('Booking Details', {
            'fields': ('slot', 'parent', 'student')
        }),
        ('Status', {
            'fields': ('status', 'notes', 'teacher_notes')
        }),
        ('Attendance', {
            'fields': ('parent_attended', 'attendance_marked_at', 'attendance_marked_by')
        }),
        ('Reminders', {
            'fields': ('reminder_sent', 'reminder_sent_at')
        }),
        ('Metadata', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
