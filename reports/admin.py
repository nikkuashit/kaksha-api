"""
Reports App Admin Configuration
"""

from django.contrib import admin
from .models import ReportTemplate, GeneratedReport, ReportCard, ReportCardTemplate


@admin.register(ReportTemplate)
class ReportTemplateAdmin(admin.ModelAdmin):
    """Admin interface for report templates."""

    list_display = ['name', 'report_type', 'is_active', 'created_at', 'updated_at']
    list_filter = ['report_type', 'is_active', 'created_at']
    search_fields = ['name', 'description']
    readonly_fields = ['id', 'created_at', 'updated_at']
    ordering = ['report_type', 'name']

    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'name', 'report_type', 'description')
        }),
        ('Configuration', {
            'fields': ('parameters', 'is_active')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(GeneratedReport)
class GeneratedReportAdmin(admin.ModelAdmin):
    """Admin interface for generated reports."""

    list_display = [
        'template',
        'generated_by',
        'format',
        'status',
        'created_at',
        'completed_at',
        'is_ready'
    ]
    list_filter = ['status', 'format', 'created_at', 'template']
    search_fields = ['template__name', 'generated_by__username']
    readonly_fields = ['id', 'is_ready', 'created_at', 'completed_at']
    ordering = ['-created_at']
    date_hierarchy = 'created_at'

    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'template', 'generated_by', 'format')
        }),
        ('Parameters & Configuration', {
            'fields': ('parameters_used',)
        }),
        ('Status & File', {
            'fields': ('status', 'file_path', 'error_message', 'is_ready')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'completed_at'),
            'classes': ('collapse',)
        }),
    )

    def is_ready(self, obj):
        """Display ready status with icon."""
        return obj.is_ready
    is_ready.boolean = True
    is_ready.short_description = 'Ready for Download'


@admin.register(ReportCardTemplate)
class ReportCardTemplateAdmin(admin.ModelAdmin):
    """Admin interface for report card templates."""

    list_display = [
        'name',
        'is_default',
        'is_active',
        'page_size',
        'orientation',
        'created_at'
    ]
    list_filter = ['is_default', 'is_active', 'page_size', 'orientation']
    search_fields = ['name', 'description']
    readonly_fields = ['id', 'created_at', 'updated_at']
    ordering = ['-is_default', 'name']

    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'name', 'description', 'is_default', 'is_active')
        }),
        ('Branding', {
            'fields': ('show_school_logo', 'show_principal_signature', 'principal_signature')
        }),
        ('Content Sections', {
            'fields': (
                'show_attendance',
                'show_remarks',
                'show_class_teacher_comments',
                'show_grades',
                'show_ranks',
                'show_percentages'
            )
        }),
        ('Layout', {
            'fields': ('page_size', 'orientation', 'layout_config')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(ReportCard)
class ReportCardAdmin(admin.ModelAdmin):
    """Admin interface for report cards."""

    list_display = [
        'student',
        'academic_year',
        'term',
        'section',
        'percentage',
        'overall_grade',
        'is_published',
        'generated_at'
    ]
    list_filter = [
        'academic_year',
        'term',
        'is_published',
        'generated_at',
        'section'
    ]
    search_fields = [
        'student__first_name',
        'student__last_name',
        'student__admission_number'
    ]
    readonly_fields = [
        'id',
        'generated_by',
        'generated_at',
        'published_at',
        'created_at',
        'updated_at'
    ]
    filter_horizontal = ['exam_types']
    ordering = ['-generated_at']
    date_hierarchy = 'generated_at'

    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'student', 'academic_year', 'section', 'term', 'exam_types')
        }),
        ('Template & PDF', {
            'fields': ('template', 'pdf_file')
        }),
        ('Performance Summary', {
            'fields': (
                'total_marks',
                'max_marks',
                'percentage',
                'overall_grade',
                'class_rank'
            )
        }),
        ('Attendance', {
            'fields': ('attendance_percentage', 'days_present', 'total_days')
        }),
        ('Remarks', {
            'fields': ('class_teacher_remarks', 'principal_remarks')
        }),
        ('Publication Status', {
            'fields': ('is_published', 'published_at')
        }),
        ('Metadata', {
            'fields': ('generated_by', 'generated_at', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    actions = ['publish_report_cards', 'unpublish_report_cards']

    def publish_report_cards(self, request, queryset):
        """Bulk publish report cards."""
        count = 0
        for report_card in queryset:
            if not report_card.is_published:
                report_card.publish()
                count += 1
        self.message_user(request, f"{count} report cards published successfully.")
    publish_report_cards.short_description = "Publish selected report cards"

    def unpublish_report_cards(self, request, queryset):
        """Bulk unpublish report cards."""
        count = 0
        for report_card in queryset:
            if report_card.is_published:
                report_card.unpublish()
                count += 1
        self.message_user(request, f"{count} report cards unpublished successfully.")
    unpublish_report_cards.short_description = "Unpublish selected report cards"
