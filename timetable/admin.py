"""
Django Admin for Timetable App
"""

from django.contrib import admin
from .models import Period, TimetableTemplate, TimetableEntry, SubstitutionEntry


@admin.register(Period)
class PeriodAdmin(admin.ModelAdmin):
    """Admin interface for Period model."""
    list_display = ['name', 'start_time', 'end_time', 'period_type', 'display_order', 'is_active', 'duration_minutes']
    list_filter = ['period_type', 'is_active']
    search_fields = ['name']
    readonly_fields = ['created_at', 'updated_at']
    ordering = ['display_order', 'start_time']

    fieldsets = (
        (None, {
            'fields': ('name', 'start_time', 'end_time', 'period_type')
        }),
        ('Display Settings', {
            'fields': ('display_order', 'is_active')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def duration_minutes(self, obj):
        """Display duration in minutes."""
        return obj.duration_minutes
    duration_minutes.short_description = 'Duration (min)'


@admin.register(TimetableTemplate)
class TimetableTemplateAdmin(admin.ModelAdmin):
    """Admin interface for TimetableTemplate model."""
    list_display = ['name', 'academic_year', 'is_default', 'is_active', 'period_count_display', 'created_at']
    list_filter = ['academic_year', 'is_default', 'is_active']
    search_fields = ['name']
    readonly_fields = ['created_at', 'updated_at']
    filter_horizontal = ['periods']
    ordering = ['-academic_year__start_date', '-is_default', 'name']

    fieldsets = (
        (None, {
            'fields': ('name', 'academic_year')
        }),
        ('Periods', {
            'fields': ('periods',)
        }),
        ('Settings', {
            'fields': ('is_default', 'is_active')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def period_count_display(self, obj):
        """Display count of periods."""
        return obj.periods.count()
    period_count_display.short_description = 'Periods'


@admin.register(TimetableEntry)
class TimetableEntryAdmin(admin.ModelAdmin):
    """Admin interface for TimetableEntry model."""
    list_display = [
        'section_name', 'subject_name', 'teacher_name', 'period_name',
        'day_name', 'room', 'is_active'
    ]
    list_filter = ['template', 'section__grade', 'day_of_week', 'period__period_type', 'is_active']
    search_fields = [
        'section__name', 'subject__name', 'teacher__user__first_name',
        'teacher__user__last_name', 'room'
    ]
    readonly_fields = ['created_at', 'updated_at']
    ordering = ['section', 'day_of_week', 'period__display_order']

    fieldsets = (
        (None, {
            'fields': ('template', 'section')
        }),
        ('Schedule Details', {
            'fields': ('period', 'day_of_week', 'room')
        }),
        ('Subject & Teacher', {
            'fields': ('subject', 'teacher')
        }),
        ('Settings', {
            'fields': ('is_active',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def section_name(self, obj):
        """Display section name."""
        return obj.section.full_name
    section_name.short_description = 'Section'
    section_name.admin_order_field = 'section__name'

    def subject_name(self, obj):
        """Display subject name."""
        return obj.subject.name if obj.subject else '-'
    subject_name.short_description = 'Subject'
    subject_name.admin_order_field = 'subject__name'

    def teacher_name(self, obj):
        """Display teacher name."""
        return obj.teacher.full_name if obj.teacher else '-'
    teacher_name.short_description = 'Teacher'

    def period_name(self, obj):
        """Display period name."""
        return obj.period.name
    period_name.short_description = 'Period'
    period_name.admin_order_field = 'period__display_order'

    def day_name(self, obj):
        """Display day name."""
        return obj.get_day_of_week_display()
    day_name.short_description = 'Day'
    day_name.admin_order_field = 'day_of_week'


@admin.register(SubstitutionEntry)
class SubstitutionEntryAdmin(admin.ModelAdmin):
    """Admin interface for SubstitutionEntry model."""
    list_display = [
        'section_name', 'subject_name', 'original_teacher_name',
        'substitute_teacher_name', 'date', 'status', 'created_by_name'
    ]
    list_filter = ['status', 'date', 'original_entry__section__grade']
    search_fields = [
        'original_entry__section__name', 'original_entry__subject__name',
        'substitute_teacher__user__first_name', 'substitute_teacher__user__last_name',
        'reason', 'notes'
    ]
    readonly_fields = ['created_at', 'updated_at', 'approved_by', 'approved_at']
    date_hierarchy = 'date'
    ordering = ['-date', '-created_at']

    fieldsets = (
        (None, {
            'fields': ('original_entry', 'substitute_teacher', 'date')
        }),
        ('Details', {
            'fields': ('reason', 'notes')
        }),
        ('Status', {
            'fields': ('status',)
        }),
        ('Approval', {
            'fields': ('approved_by', 'approved_at'),
            'classes': ('collapse',)
        }),
        ('Audit', {
            'fields': ('created_by', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def section_name(self, obj):
        """Display section name."""
        return obj.original_entry.section.full_name
    section_name.short_description = 'Section'

    def subject_name(self, obj):
        """Display subject name."""
        if obj.original_entry.subject:
            return obj.original_entry.subject.name
        return obj.original_entry.period.name
    subject_name.short_description = 'Subject/Period'

    def original_teacher_name(self, obj):
        """Display original teacher name."""
        if obj.original_entry.teacher:
            return obj.original_entry.teacher.full_name
        return '-'
    original_teacher_name.short_description = 'Original Teacher'

    def substitute_teacher_name(self, obj):
        """Display substitute teacher name."""
        return obj.substitute_teacher.full_name
    substitute_teacher_name.short_description = 'Substitute Teacher'

    def created_by_name(self, obj):
        """Display created by user name."""
        if obj.created_by:
            return f"{obj.created_by.user.first_name} {obj.created_by.user.last_name}"
        return '-'
    created_by_name.short_description = 'Created By'
