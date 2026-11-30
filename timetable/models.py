"""
Timetable App - Timetable/Schedule Management

This module handles:
- Period definitions (class periods, breaks, lunch, assembly)
- Timetable templates (weekly schedules)
- Timetable entries (subject-teacher-section assignments per period/day)
- Substitution management (teacher substitutions)
"""

import uuid
from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator

from tenants.models import TenantScopedModel


class Period(TenantScopedModel):
    """
    Defines a time period in the school day (e.g., Period 1, Break, Lunch, Assembly).
    Periods are reusable across different timetable templates.
    """
    PERIOD_TYPE_CHOICES = [
        ('regular', 'Regular Class'),
        ('break', 'Break'),
        ('lunch', 'Lunch'),
        ('assembly', 'Assembly'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    name = models.CharField(
        max_length=100,
        help_text='Period name (e.g., "Period 1", "Morning Break", "Lunch Break")'
    )
    start_time = models.TimeField(help_text='Period start time')
    end_time = models.TimeField(help_text='Period end time')

    period_type = models.CharField(
        max_length=20,
        choices=PERIOD_TYPE_CHOICES,
        default='regular',
        help_text='Type of period'
    )

    display_order = models.IntegerField(
        default=0,
        help_text='Order for display purposes (lower numbers appear first)'
    )

    is_active = models.BooleanField(
        default=True,
        help_text='Is this period currently active?'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'start_time']
        indexes = [
            models.Index(fields=['display_order', 'start_time']),
            models.Index(fields=['is_active']),
            models.Index(fields=['period_type']),
        ]
        verbose_name = 'Period'
        verbose_name_plural = 'Periods'

    def __str__(self):
        return f"{self.name} ({self.start_time.strftime('%I:%M %p')} - {self.end_time.strftime('%I:%M %p')})"

    @property
    def duration_minutes(self):
        """Calculate duration in minutes."""
        from datetime import datetime, timedelta
        start = datetime.combine(datetime.today(), self.start_time)
        end = datetime.combine(datetime.today(), self.end_time)
        duration = end - start
        return int(duration.total_seconds() / 60)


class TimetableTemplate(models.Model):
    """
    Timetable template defining the structure for a school year.
    Links to periods to define the daily schedule structure.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    name = models.CharField(
        max_length=200,
        help_text='Template name (e.g., "Standard 2024-25", "Primary School Schedule")'
    )

    academic_year = models.ForeignKey(
        'academics.AcademicYear',
        on_delete=models.CASCADE,
        related_name='timetable_templates',
        help_text='Academic year this template belongs to'
    )

    periods = models.ManyToManyField(
        Period,
        related_name='timetable_templates',
        help_text='Periods included in this template'
    )

    is_default = models.BooleanField(
        default=False,
        help_text='Is this the default template for the academic year?'
    )

    is_active = models.BooleanField(
        default=True,
        help_text='Is this template currently active?'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-academic_year__start_date', '-is_default', 'name']
        unique_together = [['name', 'academic_year']]
        indexes = [
            models.Index(fields=['academic_year', 'is_default']),
            models.Index(fields=['is_active']),
        ]
        verbose_name = 'Timetable Template'
        verbose_name_plural = 'Timetable Templates'

    def __str__(self):
        default_marker = " (Default)" if self.is_default else ""
        return f"{self.name} - {self.academic_year.name}{default_marker}"

    def save(self, *args, **kwargs):
        """Ensure only one default template per academic year."""
        if self.is_default:
            TimetableTemplate.objects.filter(
                academic_year=self.academic_year,
                is_default=True
            ).exclude(pk=self.pk).update(is_default=False)
        super().save(*args, **kwargs)


class TimetableEntry(models.Model):
    """
    Individual timetable entry linking a section, subject, teacher, and period for a specific day.
    This is the core model that defines "who teaches what to whom, when".
    """
    DAY_OF_WEEK_CHOICES = [
        (0, 'Monday'),
        (1, 'Tuesday'),
        (2, 'Wednesday'),
        (3, 'Thursday'),
        (4, 'Friday'),
        (5, 'Saturday'),
        (6, 'Sunday'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    template = models.ForeignKey(
        TimetableTemplate,
        on_delete=models.CASCADE,
        related_name='entries',
        help_text='Timetable template this entry belongs to'
    )

    section = models.ForeignKey(
        'academics.Section',
        on_delete=models.CASCADE,
        related_name='timetable_entries',
        help_text='Section this entry is for'
    )

    subject = models.ForeignKey(
        'academics.Subject',
        on_delete=models.CASCADE,
        related_name='timetable_entries',
        null=True,
        blank=True,
        help_text='Subject being taught (null for non-academic periods like breaks)'
    )

    teacher = models.ForeignKey(
        'hr.EmployeeProfile',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='timetable_entries',
        help_text='Teacher assigned to teach this period'
    )

    period = models.ForeignKey(
        Period,
        on_delete=models.CASCADE,
        related_name='timetable_entries',
        help_text='Period when this class occurs'
    )

    day_of_week = models.IntegerField(
        choices=DAY_OF_WEEK_CHOICES,
        validators=[MinValueValidator(0), MaxValueValidator(6)],
        help_text='Day of the week (0=Monday, 6=Sunday)'
    )

    room = models.CharField(
        max_length=50,
        blank=True,
        help_text='Room number or location (optional)'
    )

    is_active = models.BooleanField(
        default=True,
        help_text='Is this entry currently active?'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['day_of_week', 'period__display_order']
        unique_together = [['template', 'section', 'period', 'day_of_week']]
        indexes = [
            models.Index(fields=['template', 'section', 'day_of_week']),
            models.Index(fields=['teacher', 'day_of_week']),
            models.Index(fields=['section', 'day_of_week']),
            models.Index(fields=['is_active']),
        ]
        verbose_name = 'Timetable Entry'
        verbose_name_plural = 'Timetable Entries'

    def __str__(self):
        subject_str = self.subject.name if self.subject else self.period.name
        teacher_str = self.teacher.full_name if self.teacher else "No Teacher"
        day_str = self.get_day_of_week_display()
        return f"{self.section} - {subject_str} - {teacher_str} ({day_str}, {self.period.name})"

    @property
    def day_name(self):
        """Get day name as string."""
        return self.get_day_of_week_display()


class SubstitutionEntry(models.Model):
    """
    Teacher substitution record for temporary teacher changes.
    Used when a teacher is absent and needs to be substituted.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    original_entry = models.ForeignKey(
        TimetableEntry,
        on_delete=models.CASCADE,
        related_name='substitutions',
        help_text='Original timetable entry being substituted'
    )

    substitute_teacher = models.ForeignKey(
        'hr.EmployeeProfile',
        on_delete=models.CASCADE,
        related_name='substitution_assignments',
        help_text='Teacher substituting for the original teacher'
    )

    date = models.DateField(
        help_text='Date of the substitution'
    )

    reason = models.TextField(
        help_text='Reason for the substitution'
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        help_text='Status of the substitution'
    )

    created_by = models.ForeignKey(
        'accounts.UserProfile',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='substitutions_created',
        help_text='User who created this substitution'
    )

    approved_by = models.ForeignKey(
        'accounts.UserProfile',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='substitutions_approved',
        help_text='User who approved this substitution'
    )

    approved_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When this substitution was approved'
    )

    notes = models.TextField(
        blank=True,
        help_text='Additional notes or remarks'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', '-created_at']
        unique_together = [['original_entry', 'date']]
        indexes = [
            models.Index(fields=['date', 'status']),
            models.Index(fields=['substitute_teacher', 'date']),
            models.Index(fields=['original_entry', 'date']),
            models.Index(fields=['status']),
        ]
        verbose_name = 'Substitution Entry'
        verbose_name_plural = 'Substitution Entries'

    def __str__(self):
        return f"Substitution for {self.original_entry.teacher.full_name if self.original_entry.teacher else 'Teacher'} on {self.date} ({self.get_status_display()})"

    def approve(self, approved_by_user):
        """Approve this substitution."""
        from django.utils import timezone
        self.status = 'approved'
        self.approved_by = approved_by_user
        self.approved_at = timezone.now()
        self.save()

    def complete(self):
        """Mark this substitution as completed."""
        self.status = 'completed'
        self.save()

    def cancel(self):
        """Cancel this substitution."""
        self.status = 'cancelled'
        self.save()
