"""
Visitor Management System

Manages all visitors entering and exiting school premises.
Features:
- Track visitor details (name, phone, purpose, photo, ID proof)
- Issue unique visitor passes
- Check-in and check-out with timestamps
- Pre-registration for expected visitors
- Visitor reports by date and purpose
- Host notification when visitor arrives
"""

import uuid
import random
import string
from datetime import date
from django.db import models
from django.contrib.auth.models import User
from django.core.validators import RegexValidator
from django.core.exceptions import ValidationError
from django.utils import timezone

from tenants.models import TenantScopedModel


def generate_pass_number():
    """Generate unique visitor pass number: VP-YYYYMMDD-XXXX"""
    today = date.today().strftime('%Y%m%d')
    random_suffix = ''.join(random.choices(string.digits, k=4))
    return f"VP-{today}-{random_suffix}"


class VisitorPurpose(TenantScopedModel):
    """
    Purpose/reason for visitor visit.
    Examples: Parent Meeting, Delivery, Official Work, Interview, etc.
    """
    PURPOSE_CATEGORIES = [
        ('parent_meeting', 'Parent Meeting'),
        ('delivery', 'Delivery'),
        ('official', 'Official Work'),
        ('interview', 'Interview/Admission'),
        ('vendor', 'Vendor/Contractor'),
        ('maintenance', 'Maintenance/Repair'),
        ('guest', 'Guest'),
        ('other', 'Other'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    category = models.CharField(max_length=50, choices=PURPOSE_CATEGORIES)
    description = models.TextField(blank=True)
    requires_approval = models.BooleanField(
        default=False,
        help_text="Requires admin approval before check-in"
    )
    color = models.CharField(
        max_length=7,
        default='#3B82F6',
        help_text="Hex color code for UI display"
    )
    is_active = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'name']
        verbose_name_plural = 'Visitor Purposes'
        unique_together = [('organization', 'name')]

    def __str__(self):
        return self.name


class Visitor(TenantScopedModel):
    """
    Visitor profile with personal details and ID proof information.
    Reusable for repeat visitors.
    """
    ID_PROOF_TYPES = [
        ('aadhaar', 'Aadhaar Card'),
        ('pan', 'PAN Card'),
        ('driving_license', 'Driving License'),
        ('voter_id', 'Voter ID'),
        ('passport', 'Passport'),
        ('other', 'Other'),
    ]

    GENDER_CHOICES = [
        ('male', 'Male'),
        ('female', 'Female'),
        ('other', 'Other'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Personal Details
    name = models.CharField(max_length=200)
    phone = models.CharField(
        max_length=15,
        validators=[
            RegexValidator(
                regex=r'^\+?1?\d{9,15}$',
                message="Phone number must be entered in the format: '+999999999'. Up to 15 digits allowed."
            )
        ]
    )
    email = models.EmailField(blank=True, null=True)
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES, blank=True)
    company = models.CharField(max_length=200, blank=True, help_text="Company/Organization name")
    address = models.TextField(blank=True)

    # ID Proof
    id_proof_type = models.CharField(max_length=50, choices=ID_PROOF_TYPES)
    id_proof_number = models.CharField(max_length=50)
    id_proof_document = models.ImageField(
        upload_to='visitors/id_proofs/%Y/%m/',
        null=True,
        blank=True,
        help_text="Scanned copy of ID proof"
    )

    # Photo
    photo = models.ImageField(
        upload_to='visitors/photos/%Y/%m/',
        null=True,
        blank=True,
        help_text="Visitor photo captured at check-in"
    )

    # Blacklist/Whitelist
    is_blacklisted = models.BooleanField(
        default=False,
        help_text="If true, visitor is denied entry"
    )
    blacklist_reason = models.TextField(blank=True)
    is_whitelisted = models.BooleanField(
        default=False,
        help_text="If true, visitor has pre-approved access (VIP, regular vendor, etc.)"
    )

    # Notes
    notes = models.TextField(blank=True)

    # Audit
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='+'
    )

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['phone']),
            models.Index(fields=['name']),
            models.Index(fields=['is_blacklisted']),
        ]

    def __str__(self):
        return f"{self.name} - {self.phone}"

    @property
    def total_visits(self):
        """Count total visits by this visitor."""
        return self.visitor_passes.count()

    @property
    def last_visit(self):
        """Get last visit pass."""
        return self.visitor_passes.filter(
            status__in=['checked_in', 'checked_out']
        ).order_by('-check_in_time').first()


class VisitorPass(models.Model):
    """
    Individual visitor pass for a specific visit.
    Tracks check-in, check-out, purpose, and host information.
    """
    STATUS_CHOICES = [
        ('expected', 'Expected'),
        ('checked_in', 'Checked In'),
        ('checked_out', 'Checked Out'),
        ('cancelled', 'Cancelled'),
        ('expired', 'Expired'),
        ('denied', 'Denied'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Pass Details
    pass_number = models.CharField(
        max_length=50,
        unique=True,
        default=generate_pass_number,
        editable=False,
        help_text="Auto-generated unique pass number"
    )

    # Visitor
    visitor = models.ForeignKey(
        Visitor,
        on_delete=models.PROTECT,
        related_name='visitor_passes'
    )

    # Purpose
    purpose = models.ForeignKey(
        VisitorPurpose,
        on_delete=models.PROTECT,
        related_name='visitor_passes'
    )
    purpose_details = models.TextField(
        blank=True,
        help_text="Additional details about the visit"
    )

    # Host (Employee to meet)
    host = models.ForeignKey(
        'hr.EmployeeProfile',
        on_delete=models.PROTECT,
        related_name='visitor_passes',
        null=True,
        blank=True,
        help_text="Employee the visitor is here to meet"
    )
    host_notified = models.BooleanField(
        default=False,
        help_text="Has the host been notified of visitor arrival?"
    )
    host_notification_time = models.DateTimeField(null=True, blank=True)

    # Expected Visit (for pre-registration)
    is_pre_registered = models.BooleanField(default=False)
    expected_date = models.DateField(null=True, blank=True)
    expected_time = models.TimeField(null=True, blank=True)

    # Check-in Details
    check_in_time = models.DateTimeField(null=True, blank=True)
    check_in_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='visitor_checkins',
        help_text="Security guard who checked in the visitor"
    )
    check_in_photo = models.ImageField(
        upload_to='visitors/checkin_photos/%Y/%m/',
        null=True,
        blank=True,
        help_text="Photo captured at check-in"
    )

    # Check-out Details
    check_out_time = models.DateTimeField(null=True, blank=True)
    check_out_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='visitor_checkouts',
        help_text="Security guard who checked out the visitor"
    )

    # Status
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='expected'
    )

    # Additional Items (for tracking items brought in/out)
    items_brought_in = models.TextField(
        blank=True,
        help_text="Items/devices brought into premises (laptop, camera, etc.)"
    )
    items_taken_out = models.TextField(
        blank=True,
        help_text="Items taken out from premises"
    )

    # Vehicle Details
    vehicle_number = models.CharField(max_length=20, blank=True)
    vehicle_type = models.CharField(
        max_length=50,
        blank=True,
        help_text="Car, Bike, Truck, etc."
    )

    # Approval (if purpose requires approval)
    requires_approval = models.BooleanField(default=False)
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_visitor_passes',
        help_text="Admin who approved the visit"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_notes = models.TextField(blank=True)

    # Denial
    denied_reason = models.TextField(blank=True)

    # Notes
    remarks = models.TextField(blank=True)

    # Audit
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_visitor_passes'
    )

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['visitor', 'status']),
            models.Index(fields=['expected_date']),
            models.Index(fields=['check_in_time']),
            models.Index(fields=['status']),
            models.Index(fields=['pass_number']),
        ]
        verbose_name = 'Visitor Pass'
        verbose_name_plural = 'Visitor Passes'

    def __str__(self):
        return f"{self.pass_number} - {self.visitor.name}"

    def clean(self):
        """Validate visitor pass data."""
        # Check if visitor is blacklisted
        if self.visitor and self.visitor.is_blacklisted:
            raise ValidationError(f"Visitor is blacklisted: {self.visitor.blacklist_reason}")

        # Validate check-out time
        if self.check_out_time and self.check_in_time:
            if self.check_out_time < self.check_in_time:
                raise ValidationError("Check-out time cannot be before check-in time.")

        # If pre-registered, expected_date is required
        if self.is_pre_registered and not self.expected_date:
            raise ValidationError("Expected date is required for pre-registered visitors.")

    def save(self, *args, **kwargs):
        """Auto-generate pass number and set requires_approval flag."""
        # Set requires_approval based on purpose
        if self.purpose and self.purpose.requires_approval:
            self.requires_approval = True

        # Auto-update status based on timestamps
        if self.status == 'denied':
            pass  # Keep denied status
        elif self.check_out_time:
            self.status = 'checked_out'
        elif self.check_in_time:
            self.status = 'checked_in'
        elif self.is_pre_registered:
            self.status = 'expected'

        super().save(*args, **kwargs)

    @property
    def duration(self):
        """Calculate visit duration in minutes."""
        if self.check_in_time and self.check_out_time:
            delta = self.check_out_time - self.check_in_time
            return int(delta.total_seconds() / 60)
        return None

    @property
    def duration_display(self):
        """Format duration as HH:MM."""
        if self.duration is None:
            return None
        hours = self.duration // 60
        minutes = self.duration % 60
        return f"{hours}h {minutes}m"

    @property
    def is_currently_inside(self):
        """Check if visitor is currently inside premises."""
        return self.status == 'checked_in' and not self.check_out_time

    def check_in(self, user, photo=None):
        """Perform check-in action."""
        if self.status == 'checked_in':
            raise ValidationError("Visitor already checked in.")

        if self.status in ('denied', 'cancelled', 'expired', 'checked_out'):
            raise ValidationError(f"Cannot check in a pass that is {self.get_status_display().lower()}.")

        if self.visitor.is_blacklisted:
            self.status = 'denied'
            self.denied_reason = f"Blacklisted: {self.visitor.blacklist_reason}"
            self.save()
            raise ValidationError(self.denied_reason)

        if self.requires_approval and not self.approved_by:
            raise ValidationError("Visit requires approval before check-in.")

        self.check_in_time = timezone.now()
        self.check_in_by = user
        self.status = 'checked_in'
        if photo:
            self.check_in_photo = photo
        self.save()

        # Notify host (implement notification logic)
        if self.host and not self.host_notified:
            self.notify_host()

    def check_out(self, user):
        """Perform check-out action."""
        if self.status != 'checked_in':
            raise ValidationError("Visitor must be checked in before checking out.")

        self.check_out_time = timezone.now()
        self.check_out_by = user
        self.status = 'checked_out'
        self.save()

    def approve(self, user, notes=''):
        """Approve the visitor pass."""
        if not self.requires_approval:
            raise ValidationError("This pass does not require approval.")

        self.approved_by = user
        self.approved_at = timezone.now()
        self.approval_notes = notes
        self.save()

    def deny(self, reason):
        """Deny the visitor entry."""
        self.status = 'denied'
        self.denied_reason = reason
        self.save()

    def cancel(self):
        """Cancel the visitor pass."""
        if self.status == 'checked_in':
            raise ValidationError("Cannot cancel a checked-in pass. Please check out first.")

        self.status = 'cancelled'
        self.save()

    def notify_host(self):
        """Send notification to host about visitor arrival."""
        if not self.host or not self.host.user:
            return

        from notifications.push import notify_and_push
        
        visitor_name = self.visitor.name
        purpose = self.purpose.name if self.purpose else 'Meeting'
        
        title = "Visitor Arrival"
        body = f"Visitor {visitor_name} has arrived for {purpose}."
        
        notify_and_push(
            user_ids=[self.host.user.id],
            organization=self.visitor.organization,
            title=title,
            body=body,
            event_type='visitor_arrival',
            related_model='visitors.VisitorPass',
            related_object_id=str(self.id)
        )

        self.host_notified = True
        self.host_notification_time = timezone.now()
        self.save()


class VisitorFeedback(models.Model):
    """
    Visitor feedback/rating for their visit experience.
    """
    RATING_CHOICES = [
        (5, 'Excellent'),
        (4, 'Good'),
        (3, 'Average'),
        (2, 'Poor'),
        (1, 'Very Poor'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    visitor_pass = models.OneToOneField(
        VisitorPass,
        on_delete=models.CASCADE,
        related_name='feedback'
    )

    # Rating
    overall_rating = models.PositiveSmallIntegerField(choices=RATING_CHOICES)
    security_rating = models.PositiveSmallIntegerField(
        choices=RATING_CHOICES,
        null=True,
        blank=True
    )
    hospitality_rating = models.PositiveSmallIntegerField(
        choices=RATING_CHOICES,
        null=True,
        blank=True
    )

    # Comments
    comments = models.TextField(blank=True)
    suggestions = models.TextField(blank=True)

    # Audit
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name_plural = 'Visitor Feedback'

    def __str__(self):
        return f"{self.visitor_pass.pass_number} - Rating: {self.overall_rating}/5"
