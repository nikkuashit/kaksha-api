"""
Communications App - Announcements, Circulars, Messages, SMS, Email

This module handles:
- Announcements (targeted to specific audiences)
- Circulars (official documents with auto-generated numbers)
- Internal messaging (between users with threading)
- SMS logs and delivery tracking
- Email logs and delivery tracking
"""

import uuid
from django.db import models
from django.contrib.auth.models import User
from django.core.validators import FileExtensionValidator

from tenants.models import TenantScopedModel


# ==============================================================================
# ANNOUNCEMENTS
# ==============================================================================

class Announcement(TenantScopedModel):
    """
    School announcements targeted to specific audiences
    """
    ANNOUNCEMENT_TYPE_CHOICES = [
        ('general', 'General'),
        ('academic', 'Academic'),
        ('event', 'Event'),
        ('emergency', 'Emergency'),
    ]

    PRIORITY_CHOICES = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('urgent', 'Urgent'),
    ]

    TARGET_AUDIENCE_CHOICES = [
        ('all', 'All'),
        ('staff', 'Staff'),
        ('parents', 'Parents'),
        ('students', 'Students'),
        ('specific_grades', 'Specific Grades'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    title = models.CharField(max_length=255)
    content = models.TextField()

    announcement_type = models.CharField(
        max_length=20,
        choices=ANNOUNCEMENT_TYPE_CHOICES,
        default='general'
    )

    priority = models.CharField(
        max_length=20,
        choices=PRIORITY_CHOICES,
        default='medium'
    )

    target_audience = models.CharField(
        max_length=50,
        choices=TARGET_AUDIENCE_CHOICES,
        default='all',
        help_text='Target audience for this announcement'
    )

    target_grades = models.ManyToManyField(
        'academics.Grade',
        blank=True,
        related_name='announcements',
        help_text='Specific grades if target_audience is specific_grades'
    )

    # DEPRECATED: single legacy attachment. Superseded by AnnouncementAttachment
    # (see `files` related name); kept so the data migration stays reversible.
    attachments = models.FileField(
        upload_to='announcements/attachments/%Y/%m/',
        null=True,
        blank=True,
        help_text='DEPRECATED: use AnnouncementAttachment'
    )

    # Publishing
    is_published = models.BooleanField(default=False)
    publish_date = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When to publish this announcement'
    )
    expiry_date = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When this announcement expires'
    )

    view_count = models.PositiveIntegerField(default=0, editable=False)

    # Audit fields
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='announcements_created'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-publish_date', '-created_at']
        indexes = [
            models.Index(fields=['is_published', 'publish_date']),
            models.Index(fields=['target_audience']),
            models.Index(fields=['announcement_type']),
            models.Index(fields=['priority']),
        ]

    def __str__(self):
        return f"{self.title} ({self.get_priority_display()})"


class AnnouncementAttachment(TenantScopedModel):
    """One file attached to an announcement (many per announcement)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    announcement = models.ForeignKey(
        Announcement, on_delete=models.CASCADE, related_name='files'
    )
    file = models.FileField(upload_to='announcements/attachments/%Y/%m/')
    original_name = models.CharField(max_length=255, blank=True)
    size = models.PositiveBigIntegerField(default=0)
    content_type = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return self.original_name or self.file.name


# ==============================================================================
# CIRCULARS
# ==============================================================================

class Circular(TenantScopedModel):
    """
    Official circulars with auto-generated numbers and PDF attachments
    """
    CATEGORY_CHOICES = [
        ('academic', 'Academic'),
        ('administrative', 'Administrative'),
        ('holiday', 'Holiday'),
        ('exam', 'Exam'),
    ]

    TARGET_AUDIENCE_CHOICES = [
        ('all', 'All'),
        ('staff', 'Staff'),
        ('parents', 'Parents'),
        ('students', 'Students'),
        ('specific_grades', 'Specific Grades'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    title = models.CharField(max_length=255)
    content = models.TextField()

    # Auto-generated circular number (e.g., CIR/2026/001)
    circular_number = models.CharField(
        max_length=50,
        editable=False,
        help_text='Auto-generated circular number'
    )

    category = models.CharField(
        max_length=20,
        choices=CATEGORY_CHOICES,
        default='academic'
    )

    target_audience = models.CharField(
        max_length=50,
        choices=TARGET_AUDIENCE_CHOICES,
        default='all'
    )

    # PDF attachment (required for circulars)
    pdf_attachment = models.FileField(
        upload_to='circulars/pdf/%Y/%m/',
        validators=[FileExtensionValidator(allowed_extensions=['pdf'])],
        help_text='PDF document for this circular'
    )

    description = models.TextField(blank=True, help_text='Short summary shown in lists')
    issue_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    requires_acknowledgment = models.BooleanField(default=False)

    # Publishing
    is_published = models.BooleanField(default=False)
    publish_date = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When to publish this circular'
    )

    # Audit fields
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='circulars_created'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-circular_number', '-created_at']
        unique_together = [('organization', 'circular_number')]
        indexes = [
            models.Index(fields=['is_published', 'publish_date']),
            models.Index(fields=['category']),
            models.Index(fields=['circular_number']),
        ]

    def __str__(self):
        return f"{self.circular_number} - {self.title}"

    def save(self, *args, **kwargs):
        """Auto-generate circular number if not set"""
        if not self.circular_number:
            from django.utils import timezone
            year = timezone.now().year
            # Get the last circular number for this year
            last_circular = Circular.all_objects.filter(
                organization=self.organization,
                circular_number__startswith=f'CIR/{year}/'
            ).order_by('-circular_number').first()

            if last_circular:
                # Extract the sequence number and increment
                last_seq = int(last_circular.circular_number.split('/')[-1])
                new_seq = last_seq + 1
            else:
                new_seq = 1

            self.circular_number = f"CIR/{year}/{new_seq:03d}"

        super().save(*args, **kwargs)


# ==============================================================================
# MESSAGES (Internal Messaging System)
# ==============================================================================

class Message(TenantScopedModel):
    """
    Internal messaging between users with threading support
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    sender = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='sent_messages'
    )

    recipient = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='received_messages'
    )

    subject = models.CharField(max_length=255)
    content = models.TextField()

    # Reading status
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)

    # Threading support
    parent_message = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='replies',
        help_text='Parent message for threading conversations'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['sender', 'created_at']),
            models.Index(fields=['recipient', 'is_read', 'created_at']),
            models.Index(fields=['parent_message']),
        ]

    def __str__(self):
        return f"{self.subject} (from {self.sender.username} to {self.recipient.username})"

    def mark_as_read(self):
        """Mark message as read"""
        if not self.is_read:
            from django.utils import timezone
            self.is_read = True
            self.read_at = timezone.now()
            self.save(update_fields=['is_read', 'read_at', 'updated_at'])


# ==============================================================================
# SMS LOGS
# ==============================================================================

class SMSLog(TenantScopedModel):
    """
    SMS delivery logs and tracking
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('sent', 'Sent'),
        ('failed', 'Failed'),
        ('delivered', 'Delivered'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    recipient_phone = models.CharField(
        max_length=20,
        help_text='Recipient phone number'
    )

    message = models.TextField(
        max_length=1000,
        help_text='SMS message content'
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )

    sent_at = models.DateTimeField(null=True, blank=True)

    # Provider response and metadata
    provider_response = models.TextField(
        blank=True,
        help_text='Response from SMS provider'
    )

    template_used = models.CharField(
        max_length=100,
        blank=True,
        help_text='SMS template identifier if template was used'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['recipient_phone']),
            models.Index(fields=['sent_at']),
        ]

    def __str__(self):
        return f"SMS to {self.recipient_phone} - {self.status}"


# ==============================================================================
# EMAIL LOGS
# ==============================================================================

class EmailLog(TenantScopedModel):
    """
    Email delivery logs and tracking with open/click tracking
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('sent', 'Sent'),
        ('failed', 'Failed'),
        ('delivered', 'Delivered'),
        ('bounced', 'Bounced'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    recipient_email = models.EmailField(
        help_text='Recipient email address'
    )

    subject = models.CharField(max_length=255)
    body = models.TextField(help_text='Email body (HTML or plain text)')

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )

    sent_at = models.DateTimeField(null=True, blank=True)
    opened_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When recipient opened the email'
    )
    clicked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When recipient clicked a link in the email'
    )

    # Provider metadata
    provider_response = models.TextField(
        blank=True,
        help_text='Response from email provider'
    )

    template_used = models.CharField(
        max_length=100,
        blank=True,
        help_text='Email template identifier if template was used'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['recipient_email']),
            models.Index(fields=['sent_at']),
        ]

    def __str__(self):
        return f"Email to {self.recipient_email} - {self.subject}"


# ==============================================================================
# PTM (PARENT-TEACHER MEETING) SYSTEM
# ==============================================================================

class PTMEvent(TenantScopedModel):
    """
    Parent-Teacher Meeting event
    Defines the date, time slots, and configuration for a PTM event
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Basic information
    name = models.CharField(
        max_length=255,
        help_text='Event name (e.g., "First Term PTM 2026")'
    )
    description = models.TextField(
        blank=True,
        help_text='Additional details about the PTM event'
    )

    # Date and time
    date = models.DateField(
        help_text='Date of the PTM event'
    )
    start_time = models.TimeField(
        help_text='Starting time of the event'
    )
    end_time = models.TimeField(
        help_text='Ending time of the event'
    )

    # Slot configuration
    slot_duration_minutes = models.IntegerField(
        default=15,
        help_text='Duration of each slot in minutes (e.g., 15, 20, 30)'
    )

    # Virtual meeting support
    is_virtual = models.BooleanField(
        default=False,
        help_text='Whether this is a virtual PTM event'
    )
    meeting_link = models.URLField(
        blank=True,
        help_text='Default meeting link for virtual PTM (teachers can override)'
    )

    # Status
    is_active = models.BooleanField(
        default=True,
        help_text='Whether this event is active and accepting bookings'
    )

    # Audit fields
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='ptm_events_created'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', '-start_time']
        indexes = [
            models.Index(fields=['date', 'is_active']),
            models.Index(fields=['created_at']),
        ]

    def __str__(self):
        return f"{self.name} - {self.date}"


class PTMSlot(models.Model):
    """
    Time slot for a teacher at a PTM event
    Teachers set their availability by creating slots
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Relations
    event = models.ForeignKey(
        PTMEvent,
        on_delete=models.CASCADE,
        related_name='slots'
    )
    teacher = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='ptm_slots',
        help_text='Teacher for this slot'
    )

    # Time slot
    start_time = models.TimeField(
        help_text='Start time of this slot'
    )
    end_time = models.TimeField(
        help_text='End time of this slot'
    )

    # Availability
    is_available = models.BooleanField(
        default=True,
        help_text='Whether this slot is available for booking'
    )

    # Virtual meeting (teacher-specific)
    meeting_link = models.URLField(
        blank=True,
        help_text='Teacher-specific meeting link (overrides event default)'
    )

    # Audit fields
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['event__date', 'start_time']
        unique_together = [['event', 'teacher', 'start_time']]
        indexes = [
            models.Index(fields=['event', 'teacher']),
            models.Index(fields=['event', 'is_available']),
            models.Index(fields=['start_time']),
        ]

    def __str__(self):
        teacher_name = self.teacher.get_full_name() or self.teacher.username
        return f"{self.event.name} - {teacher_name} ({self.start_time}-{self.end_time})"


class PTMBooking(models.Model):
    """
    Booking of a PTM slot by a parent for a specific student
    """
    STATUS_CHOICES = [
        ('booked', 'Booked'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
        ('no_show', 'No Show'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Relations
    slot = models.ForeignKey(
        PTMSlot,
        on_delete=models.CASCADE,
        related_name='bookings'
    )
    parent = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='ptm_bookings',
        help_text='Parent who made the booking'
    )
    student = models.ForeignKey(
        'academics.Student',
        on_delete=models.CASCADE,
        related_name='ptm_bookings',
        help_text='Student for whom the booking is made'
    )

    # Status
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='booked'
    )

    # Notes
    notes = models.TextField(
        blank=True,
        help_text='Notes from parent about topics to discuss'
    )
    teacher_notes = models.TextField(
        blank=True,
        help_text='Notes from teacher after the meeting'
    )

    # Attendance tracking
    parent_attended = models.BooleanField(
        default=False,
        help_text='Whether parent attended the meeting'
    )
    attendance_marked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When attendance was marked'
    )
    attendance_marked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ptm_attendance_marked',
        help_text='Who marked the attendance'
    )

    # Reminder tracking
    reminder_sent = models.BooleanField(
        default=False,
        help_text='Whether reminder has been sent'
    )
    reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text='When reminder was sent'
    )

    # Audit fields
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['slot__event__date', 'slot__start_time']
        unique_together = [['slot', 'student']]  # One booking per student per slot
        indexes = [
            models.Index(fields=['parent', 'status']),
            models.Index(fields=['student', 'status']),
            models.Index(fields=['slot', 'status']),
            models.Index(fields=['status']),
            models.Index(fields=['created_at']),
        ]

    def __str__(self):
        return f"{self.student} - {self.slot.teacher.get_full_name()} ({self.get_status_display()})"

    def clean(self):
        """Validate booking (only the checks that apply to the current transition)."""
        from django.core.exceptions import ValidationError

        if self._state.adding:
            # A brand-new booking needs a free slot on an active event
            if not self.slot.is_available:
                raise ValidationError('This slot is not available for booking')
            if not self.slot.event.is_active:
                raise ValidationError('This PTM event is not accepting bookings')

        # Never allow two active bookings on one slot (the booking itself is excluded)
        if self.status == 'booked':
            existing_booking = PTMBooking.objects.filter(
                slot=self.slot,
                status='booked'
            ).exclude(pk=self.pk).first()

            if existing_booking:
                raise ValidationError('This slot is already booked')

    def save(self, *args, **kwargs):
        """Validate before saving"""
        self.clean()
        super().save(*args, **kwargs)

        # Update slot availability when booking status changes
        if self.status == 'booked':
            if self.slot.is_available:
                self.slot.is_available = False
                self.slot.save(update_fields=['is_available', 'updated_at'])
        elif self.status in ['cancelled', 'completed', 'no_show']:
            # Check if there are other active bookings for this slot
            other_bookings = PTMBooking.objects.filter(
                slot=self.slot,
                status='booked'
            ).exclude(pk=self.pk).exists()

            if not other_bookings and not self.slot.is_available:
                self.slot.is_available = True
                self.slot.save(update_fields=['is_available', 'updated_at'])


# ==============================================================================
# CIRCULAR ACKNOWLEDGMENTS
# ==============================================================================

class CircularAcknowledgment(TenantScopedModel):
    """A user's acknowledgment that they have read a circular."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    circular = models.ForeignKey(
        Circular, on_delete=models.CASCADE, related_name='acknowledgments'
    )
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='circular_acknowledgments'
    )
    comments = models.TextField(blank=True)
    acknowledged_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-acknowledged_at']
        constraints = [
            models.UniqueConstraint(
                fields=['circular', 'user'], name='unique_circular_acknowledgment'
            ),
        ]

    def __str__(self):
        return f"{self.user_id} acknowledged {self.circular_id}"
