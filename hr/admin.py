"""
HR Admin Configuration

Provides Django admin interfaces for HR management:
- Departments and Designations
- Employee Profiles with reporting structure
- Leave Types, Policies, and Balances
- Leave Requests with approval workflow
"""

from django.contrib import admin
from django.utils.html import format_html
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


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'department_type', 'employee_count', 'is_active']
    list_filter = ['department_type', 'is_active']
    search_fields = ['name', 'code']
    ordering = ['name']

    def employee_count(self, obj):
        return obj.employees.filter(employment_status='active').count()
    employee_count.short_description = 'Active Employees'


@admin.register(Designation)
class DesignationAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'category', 'level', 'can_approve_leave', 'can_manage_department', 'is_active']
    list_filter = ['category', 'level', 'can_approve_leave', 'is_active']
    search_fields = ['name', 'code']
    ordering = ['-level', 'name']


class SubordinatesInline(admin.TabularInline):
    model = EmployeeProfile
    fk_name = 'reports_to'
    extra = 0
    fields = ['user', 'employee_code', 'department', 'designation']
    readonly_fields = ['user', 'employee_code', 'department', 'designation']
    can_delete = False
    verbose_name = 'Subordinate'
    verbose_name_plural = 'Direct Subordinates'

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(EmployeeProfile)
class EmployeeProfileAdmin(admin.ModelAdmin):
    list_display = [
        'employee_code', 'full_name', 'department', 'designation',
        'is_department_head', 'reports_to_display', 'employment_status', 'joining_date'
    ]
    list_filter = ['department', 'designation', 'employment_status', 'employment_type', 'is_department_head']
    search_fields = ['employee_code', 'user__first_name', 'user__last_name', 'user__email']
    ordering = ['user__first_name', 'user__last_name']
    raw_id_fields = ['user', 'reports_to']
    inlines = [SubordinatesInline]

    fieldsets = (
        ('Basic Information', {
            'fields': ('user', 'employee_code')
        }),
        ('Department & Role', {
            'fields': ('department', 'designation', 'is_department_head', 'reports_to')
        }),
        ('Employment Details', {
            'fields': ('joining_date', 'confirmation_date', 'employment_status', 'employment_type', 'work_days_per_week')
        }),
        ('Exit Details', {
            'fields': ('resignation_date', 'last_working_date', 'exit_reason'),
            'classes': ('collapse',)
        }),
    )

    def full_name(self, obj):
        return obj.user.get_full_name() or obj.user.username
    full_name.short_description = 'Name'
    full_name.admin_order_field = 'user__first_name'

    def reports_to_display(self, obj):
        if obj.reports_to:
            return obj.reports_to.full_name
        return '-'
    reports_to_display.short_description = 'Reports To'


@admin.register(LeaveType)
class LeaveTypeAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'code', 'is_paid', 'requires_document',
        'min_days_notice', 'max_consecutive_days', 'color_display',
        'is_applyable', 'is_active'
    ]
    list_filter = ['is_paid', 'requires_document', 'applicable_gender', 'is_applyable', 'is_active']
    search_fields = ['name', 'code']
    ordering = ['display_order', 'name']

    def color_display(self, obj):
        return format_html(
            '<span style="background-color: {}; padding: 2px 10px; color: white; border-radius: 3px;">{}</span>',
            obj.color, obj.color
        )
    color_display.short_description = 'Color'


@admin.register(LeavePolicy)
class LeavePolicyAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'leave_type', 'annual_quota', 'proration_method',
        'carryforward_type', 'effective_from', 'is_active'
    ]
    list_filter = ['leave_type', 'proration_method', 'carryforward_type', 'accrual_type', 'is_active']
    search_fields = ['name', 'leave_type__name']
    filter_horizontal = ['applicable_designations']
    ordering = ['leave_type__name', '-effective_from']

    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'leave_type', 'annual_quota')
        }),
        ('Applicability', {
            'fields': ('applicable_to_all', 'applicable_designations')
        }),
        ('Proration & Accrual', {
            'fields': ('proration_method', 'accrual_type')
        }),
        ('Carryforward Rules', {
            'fields': ('carryforward_type', 'max_carryforward_days', 'carryforward_expiry_months')
        }),
        ('Encashment Rules', {
            'fields': ('allow_encashment', 'min_balance_for_encashment', 'max_encashment_days'),
            'classes': ('collapse',)
        }),
        ('Validity', {
            'fields': ('effective_from', 'effective_to', 'is_active')
        }),
    )


@admin.register(LeaveBalance)
class LeaveBalanceAdmin(admin.ModelAdmin):
    list_display = [
        'employee', 'leave_type', 'year', 'opening_balance',
        'annual_quota', 'used', 'pending', 'available_balance'
    ]
    list_filter = ['year', 'leave_type']
    search_fields = ['employee__user__first_name', 'employee__user__last_name', 'employee__employee_code']
    ordering = ['-year', 'employee__user__first_name']
    raw_id_fields = ['employee']

    def available_balance(self, obj):
        balance = obj.available_balance
        color = 'green' if balance > 0 else 'red' if balance < 0 else 'gray'
        return format_html('<span style="color: {};">{}</span>', color, balance)
    available_balance.short_description = 'Available'


class LeaveApprovalInline(admin.TabularInline):
    model = LeaveApproval
    extra = 0
    fields = ['sequence', 'approver', 'status', 'comments', 'acted_at']
    readonly_fields = ['sequence', 'approver', 'acted_at']
    can_delete = False


@admin.register(LeaveRequest)
class LeaveRequestAdmin(admin.ModelAdmin):
    list_display = [
        'id_short', 'employee', 'leave_type', 'start_date', 'end_date',
        'total_days', 'status_display', 'current_approver', 'submitted_at'
    ]
    list_filter = ['status', 'leave_type', 'start_date']
    search_fields = ['employee__user__first_name', 'employee__user__last_name', 'employee__employee_code']
    ordering = ['-created_at']
    raw_id_fields = ['employee', 'current_approver', 'final_approver']
    inlines = [LeaveApprovalInline]
    date_hierarchy = 'start_date'

    fieldsets = (
        ('Employee', {
            'fields': ('employee',)
        }),
        ('Leave Details', {
            'fields': ('leave_type', 'start_date', 'end_date', 'start_duration_type', 'end_duration_type', 'reason')
        }),
        ('Additional Info', {
            'fields': ('contact_during_leave', 'document')
        }),
        ('Status', {
            'fields': ('status', 'current_approver', 'final_approver', 'submitted_at')
        }),
    )

    def id_short(self, obj):
        return str(obj.id)[:8]
    id_short.short_description = 'ID'

    def status_display(self, obj):
        colors = {
            'draft': 'gray',
            'pending': 'orange',
            'approved': 'green',
            'rejected': 'red',
            'cancelled': 'gray',
            'partially_approved': 'blue',
        }
        return format_html(
            '<span style="background-color: {}; padding: 2px 8px; color: white; border-radius: 3px;">{}</span>',
            colors.get(obj.status, 'gray'), obj.get_status_display()
        )
    status_display.short_description = 'Status'


@admin.register(LeaveApproval)
class LeaveApprovalAdmin(admin.ModelAdmin):
    list_display = ['leave_request', 'approver', 'sequence', 'status', 'acted_at']
    list_filter = ['status']
    search_fields = ['leave_request__employee__user__first_name', 'approver__user__first_name']
    ordering = ['leave_request', 'sequence']


@admin.register(LeaveBalanceAuditLog)
class LeaveBalanceAuditLogAdmin(admin.ModelAdmin):
    list_display = ['leave_balance', 'action', 'days_change', 'balance_before', 'balance_after', 'performed_by', 'created_at']
    list_filter = ['action', 'created_at']
    search_fields = ['leave_balance__employee__user__first_name', 'reference']
    ordering = ['-created_at']
    readonly_fields = ['leave_balance', 'action', 'days_change', 'balance_before', 'balance_after', 'reference', 'notes', 'performed_by', 'created_at']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Holiday)
class HolidayAdmin(admin.ModelAdmin):
    list_display = ['name', 'date', 'holiday_type', 'is_optional', 'year']
    list_filter = ['year', 'holiday_type', 'is_optional']
    search_fields = ['name']
    ordering = ['date']
    filter_horizontal = ['applicable_departments']
    date_hierarchy = 'date'


@admin.register(StaffAttendance)
class StaffAttendanceAdmin(admin.ModelAdmin):
    """
    Admin for staff attendance records with geo-selfie verification.
    Allows manual override for exceptional cases.
    """
    list_display = [
        'date', 'employee', 'check_in_time_display', 'check_out_time_display',
        'hours_worked_display', 'status_display', 'geofence_status', 'sync_status'
    ]
    list_filter = ['status', 'date', 'sync_status', 'check_in_within_geofence', 'check_out_within_geofence']
    search_fields = ['employee__user__first_name', 'employee__user__last_name', 'employee__employee_code']
    ordering = ['-date', '-check_in_time']
    raw_id_fields = ['employee']
    date_hierarchy = 'date'
    readonly_fields = [
        'created_at', 'updated_at', 'hours_worked',
        'check_in_photo_preview', 'check_out_photo_preview'
    ]

    fieldsets = (
        ('Employee & Date', {
            'fields': ('employee', 'date')
        }),
        ('Check-In Details', {
            'fields': (
                'check_in_time', 'check_in_photo', 'check_in_photo_preview',
                'check_in_latitude', 'check_in_longitude', 'check_in_within_geofence'
            )
        }),
        ('Check-Out Details', {
            'fields': (
                'check_out_time', 'check_out_photo', 'check_out_photo_preview',
                'check_out_latitude', 'check_out_longitude', 'check_out_within_geofence'
            )
        }),
        ('Calculated Fields', {
            'fields': ('hours_worked', 'status', 'sync_status'),
            'classes': ('collapse',)
        }),
        ('Notes', {
            'fields': ('notes',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def check_in_time_display(self, obj):
        if obj.check_in_time:
            return obj.check_in_time.strftime('%I:%M %p')
        return '-'
    check_in_time_display.short_description = 'Check In'

    def check_out_time_display(self, obj):
        if obj.check_out_time:
            return obj.check_out_time.strftime('%I:%M %p')
        return '-'
    check_out_time_display.short_description = 'Check Out'

    def status_display(self, obj):
        colors = {
            'checked_in': 'blue',
            'checked_out': 'green',
            'absent': 'red',
            'on_leave': 'orange',
            'half_day': 'yellow',
        }
        return format_html(
            '<span style="background-color: {}; padding: 2px 8px; color: white; border-radius: 3px;">{}</span>',
            colors.get(obj.status, 'gray'), obj.get_status_display()
        )
    status_display.short_description = 'Status'

    def geofence_status(self, obj):
        """Display geofence verification status"""
        statuses = []
        if obj.check_in_time:
            icon = '✓' if obj.check_in_within_geofence else '✗'
            color = 'green' if obj.check_in_within_geofence else 'red'
            statuses.append(f'<span style="color: {color};">In: {icon}</span>')
        if obj.check_out_time:
            icon = '✓' if obj.check_out_within_geofence else '✗'
            color = 'green' if obj.check_out_within_geofence else 'red'
            statuses.append(f'<span style="color: {color};">Out: {icon}</span>')
        return format_html(' | '.join(statuses)) if statuses else '-'
    geofence_status.short_description = 'Geofence'

    def check_in_photo_preview(self, obj):
        if obj.check_in_photo:
            return format_html(
                '<a href="{}" target="_blank"><img src="{}" width="100" /></a>',
                obj.check_in_photo.url, obj.check_in_photo.url
            )
        return '-'
    check_in_photo_preview.short_description = 'Check-In Photo'

    def check_out_photo_preview(self, obj):
        if obj.check_out_photo:
            return format_html(
                '<a href="{}" target="_blank"><img src="{}" width="100" /></a>',
                obj.check_out_photo.url, obj.check_out_photo.url
            )
        return '-'
    check_out_photo_preview.short_description = 'Check-Out Photo'

    actions = ['mark_as_present', 'mark_as_absent', 'mark_as_on_leave']

    def mark_as_present(self, request, queryset):
        """Admin action to manually mark attendance as present"""
        updated = queryset.update(status='checked_out')
        self.message_user(request, f'{updated} attendance records marked as present.')
    mark_as_present.short_description = 'Mark selected as present'

    def mark_as_absent(self, request, queryset):
        """Admin action to manually mark attendance as absent"""
        updated = queryset.update(status='absent')
        self.message_user(request, f'{updated} attendance records marked as absent.')
    mark_as_absent.short_description = 'Mark selected as absent'

    def mark_as_on_leave(self, request, queryset):
        """Admin action to manually mark attendance as on leave"""
        updated = queryset.update(status='on_leave')
        self.message_user(request, f'{updated} attendance records marked as on leave.')
    mark_as_on_leave.short_description = 'Mark selected as on leave'


@admin.register(AttendanceOverrideRequest)
class AttendanceOverrideRequestAdmin(admin.ModelAdmin):
    """
    Admin for attendance override requests.
    Allows reviewing and approving/rejecting override requests.
    """
    list_display = [
        'id_short', 'employee_name', 'attendance_date', 'status_display',
        'created_at', 'reviewed_by_display', 'reviewed_at'
    ]
    list_filter = ['status', 'created_at', 'reviewed_at']
    search_fields = [
        'attendance__employee__user__first_name',
        'attendance__employee__user__last_name',
        'attendance__employee__employee_code',
        'reason', 'admin_comments'
    ]
    ordering = ['-created_at']
    raw_id_fields = ['attendance', 'reviewed_by']
    readonly_fields = ['created_at', 'updated_at']

    fieldsets = (
        ('Request Details', {
            'fields': ('attendance', 'reason', 'status')
        }),
        ('Admin Review', {
            'fields': ('reviewed_by', 'reviewed_at', 'admin_comments')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def id_short(self, obj):
        return str(obj.id)[:8]
    id_short.short_description = 'ID'

    def employee_name(self, obj):
        return obj.attendance.employee.full_name
    employee_name.short_description = 'Employee'
    employee_name.admin_order_field = 'attendance__employee__user__first_name'

    def attendance_date(self, obj):
        return obj.attendance.date
    attendance_date.short_description = 'Date'
    attendance_date.admin_order_field = 'attendance__date'

    def status_display(self, obj):
        colors = {
            'pending': 'orange',
            'approved': 'green',
            'rejected': 'red',
        }
        return format_html(
            '<span style="background-color: {}; padding: 2px 8px; color: white; border-radius: 3px;">{}</span>',
            colors.get(obj.status, 'gray'), obj.get_status_display()
        )
    status_display.short_description = 'Status'

    def reviewed_by_display(self, obj):
        if obj.reviewed_by:
            return obj.reviewed_by.get_full_name() or obj.reviewed_by.username
        return '-'
    reviewed_by_display.short_description = 'Reviewed By'

    actions = ['approve_requests', 'reject_requests']

    def approve_requests(self, request, queryset):
        """Admin action to approve selected override requests"""
        from django.utils import timezone
        pending = queryset.filter(status='pending')
        count = pending.update(
            status='approved',
            reviewed_by=request.user,
            reviewed_at=timezone.now(),
            admin_comments='Bulk approved by admin'
        )
        self.message_user(request, f'{count} override requests approved.')
    approve_requests.short_description = 'Approve selected requests'

    def reject_requests(self, request, queryset):
        """Admin action to reject selected override requests"""
        from django.utils import timezone
        pending = queryset.filter(status='pending')
        count = pending.update(
            status='rejected',
            reviewed_by=request.user,
            reviewed_at=timezone.now(),
            admin_comments='Bulk rejected by admin'
        )
        self.message_user(request, f'{count} override requests rejected.')
    reject_requests.short_description = 'Reject selected requests'
