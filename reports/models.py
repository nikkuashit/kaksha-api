"""
Reports & Analytics App - Report Templates and Generated Reports

This module handles:
- Report template configuration
- Report generation and tracking
- Various report types (student, attendance, fee, academic, staff)
"""

import uuid
from django.db import models
from django.contrib.auth.models import User

from tenants.models import TenantScopedModel


class ReportTemplate(TenantScopedModel):
    """
    Report template configuration.
    Defines the structure and parameters for different types of reports.
    """
    REPORT_TYPE_CHOICES = [
        ('student', 'Student Report'),
        ('attendance', 'Attendance Report'),
        ('fee', 'Fee Report'),
        ('academic', 'Academic Report'),
        ('staff', 'Staff Report'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    name = models.CharField(
        max_length=200,
        help_text="Template name (e.g., 'Monthly Attendance Report')"
    )
    report_type = models.CharField(
        max_length=20,
        choices=REPORT_TYPE_CHOICES,
        help_text="Category of report"
    )
    description = models.TextField(
        blank=True,
        help_text="Description of what this report generates"
    )

    # Configurable parameters stored as JSON
    # Example: {"date_range": "monthly", "include_charts": true, "filters": {...}}
    parameters = models.JSONField(
        default=dict,
        blank=True,
        help_text="Configurable parameters for this report template"
    )

    is_active = models.BooleanField(
        default=True,
        help_text="Is this template available for use?"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['report_type', 'name']
        verbose_name = "Report Template"
        verbose_name_plural = "Report Templates"
        indexes = [
            models.Index(fields=['report_type', 'is_active']),
        ]

    def __str__(self):
        return f"{self.name} ({self.get_report_type_display()})"


class GeneratedReport(models.Model):
    """
    Track generated reports with their status and file paths.
    Maintains history of all report generation requests.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('generating', 'Generating'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    FORMAT_CHOICES = [
        ('pdf', 'PDF'),
        ('excel', 'Excel'),
        ('csv', 'CSV'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    template = models.ForeignKey(
        ReportTemplate,
        on_delete=models.CASCADE,
        related_name='generated_reports',
        help_text="Report template used for generation"
    )

    generated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='generated_reports',
        help_text="User who requested this report"
    )

    # Parameters used for this specific report generation
    parameters_used = models.JSONField(
        default=dict,
        help_text="Actual parameters used for generating this report"
    )

    # File information
    file_path = models.FileField(
        upload_to='reports/%Y/%m/%d/',
        null=True,
        blank=True,
        help_text="Generated report file"
    )
    format = models.CharField(
        max_length=10,
        choices=FORMAT_CHOICES,
        default='pdf',
        help_text="Report format"
    )

    # Status tracking
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        help_text="Current generation status"
    )
    error_message = models.TextField(
        blank=True,
        help_text="Error details if generation failed"
    )

    # Timestamps
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When report generation was requested"
    )
    completed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When report generation completed"
    )

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Generated Report"
        verbose_name_plural = "Generated Reports"
        indexes = [
            models.Index(fields=['status', '-created_at']),
            models.Index(fields=['generated_by', '-created_at']),
            models.Index(fields=['template', '-created_at']),
        ]

    def __str__(self):
        return f"{self.template.name} - {self.get_status_display()} ({self.created_at.strftime('%Y-%m-%d %H:%M')})"

    @property
    def is_ready(self):
        """Check if report is ready for download."""
        return self.status == 'completed' and self.file_path


class ReportCardTemplate(TenantScopedModel):
    """
    Customizable report card template configuration.
    Defines the layout, sections, and branding for report cards.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    name = models.CharField(
        max_length=200,
        help_text="Template name (e.g., 'Standard Report Card', 'Detailed Report Card')"
    )
    description = models.TextField(
        blank=True,
        help_text="Description of this template"
    )

    # School branding
    show_school_logo = models.BooleanField(
        default=True,
        help_text="Display school logo on report card"
    )
    show_principal_signature = models.BooleanField(
        default=True,
        help_text="Display principal signature on report card"
    )
    principal_signature = models.ImageField(
        upload_to='report_cards/signatures/',
        null=True,
        blank=True,
        help_text="Principal's signature image"
    )

    # Content sections
    show_attendance = models.BooleanField(
        default=True,
        help_text="Include attendance percentage"
    )
    show_remarks = models.BooleanField(
        default=True,
        help_text="Include subject teacher remarks"
    )
    show_class_teacher_comments = models.BooleanField(
        default=True,
        help_text="Include class teacher comments section"
    )
    show_grades = models.BooleanField(
        default=True,
        help_text="Show letter grades"
    )
    show_ranks = models.BooleanField(
        default=True,
        help_text="Show class ranks"
    )
    show_percentages = models.BooleanField(
        default=True,
        help_text="Show percentage scores"
    )

    # Layout configuration
    page_size = models.CharField(
        max_length=10,
        choices=[('A4', 'A4'), ('Letter', 'Letter')],
        default='A4',
        help_text="PDF page size"
    )
    orientation = models.CharField(
        max_length=20,
        choices=[('portrait', 'Portrait'), ('landscape', 'Landscape')],
        default='portrait',
        help_text="Page orientation"
    )

    # Template settings stored as JSON
    # Example: {"header_color": "#0066cc", "font_family": "Helvetica", "custom_fields": [...]}
    layout_config = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional layout configuration options"
    )

    is_default = models.BooleanField(
        default=False,
        help_text="Is this the default template?"
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Is this template available for use?"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_default', 'name']
        verbose_name = "Report Card Template"
        verbose_name_plural = "Report Card Templates"
        indexes = [
            models.Index(fields=['is_active', 'is_default']),
        ]

    def __str__(self):
        default_tag = " (Default)" if self.is_default else ""
        return f"{self.name}{default_tag}"

    def save(self, *args, **kwargs):
        """Ensure only one default template exists"""
        if self.is_default:
            ReportCardTemplate.all_objects.filter(
                organization=self.organization, is_default=True
            ).exclude(pk=self.pk).update(is_default=False)
        super().save(*args, **kwargs)


class ReportCard(models.Model):
    """
    Generated report card for a student for a specific term/academic year.
    Stores both the generated PDF and metadata about the report card.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    student = models.ForeignKey(
        'academics.Student',
        on_delete=models.CASCADE,
        related_name='report_cards',
        help_text="Student this report card belongs to"
    )
    academic_year = models.ForeignKey(
        'academics.AcademicYear',
        on_delete=models.CASCADE,
        related_name='report_cards',
        help_text="Academic year for this report card"
    )
    section = models.ForeignKey(
        'academics.Section',
        on_delete=models.CASCADE,
        related_name='report_cards',
        null=True,
        blank=True,
        help_text="Section student was in during this period"
    )

    # Term/Exam type
    term = models.CharField(
        max_length=100,
        help_text="Term or exam period (e.g., 'Term 1', 'Half Yearly', 'Annual')"
    )
    exam_types = models.ManyToManyField(
        'academics.ExamType',
        related_name='report_cards',
        help_text="Exam types included in this report card"
    )

    # Template used
    template = models.ForeignKey(
        ReportCardTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='report_cards',
        help_text="Template used to generate this report card"
    )

    # Generated PDF
    pdf_file = models.FileField(
        upload_to='report_cards/%Y/%m/',
        null=True,
        blank=True,
        help_text="Generated report card PDF"
    )

    # Summary statistics
    total_marks = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Total marks obtained across all subjects"
    )
    max_marks = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Maximum marks possible across all subjects"
    )
    percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Overall percentage"
    )
    overall_grade = models.CharField(
        max_length=5,
        blank=True,
        help_text="Overall grade"
    )
    class_rank = models.IntegerField(
        null=True,
        blank=True,
        help_text="Rank in class"
    )

    # Attendance
    attendance_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Attendance percentage for the term"
    )
    days_present = models.IntegerField(
        null=True,
        blank=True,
        help_text="Number of days present"
    )
    total_days = models.IntegerField(
        null=True,
        blank=True,
        help_text="Total working days in the term"
    )

    # Remarks
    class_teacher_remarks = models.TextField(
        blank=True,
        help_text="Class teacher's comments/remarks"
    )
    principal_remarks = models.TextField(
        blank=True,
        help_text="Principal's comments/remarks"
    )

    # Generation metadata
    generated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='generated_report_cards',
        help_text="User who generated this report card"
    )
    generated_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When this report card was generated"
    )

    # Publication status
    is_published = models.BooleanField(
        default=False,
        help_text="Is this report card visible to parents?"
    )
    published_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this report card was published to parents"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-generated_at']
        verbose_name = "Report Card"
        verbose_name_plural = "Report Cards"
        indexes = [
            models.Index(fields=['student', 'academic_year']),
            models.Index(fields=['academic_year', 'section']),
            models.Index(fields=['is_published', '-generated_at']),
            models.Index(fields=['term', 'academic_year']),
        ]
        unique_together = [['student', 'academic_year', 'term']]

    def __str__(self):
        return f"{self.student.full_name} - {self.term} ({self.academic_year.name})"

    def publish(self):
        """Publish report card to parents"""
        from django.utils import timezone
        self.is_published = True
        self.published_at = timezone.now()
        self.save()

    def unpublish(self):
        """Unpublish report card"""
        self.is_published = False
        self.published_at = None
        self.save()
