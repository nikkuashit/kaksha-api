"""
Notifications App - Communication & Notification System

This module handles:
- Notification templates for different events
- User notifications (in-app, email, SMS, push)
- User notification preferences
- Notification delivery tracking
"""

import uuid
from django.db import models
from django.contrib.auth.models import User

from tenants.models import TenantScopedModel


# ==============================================================================
# NOTIFICATION TEMPLATES
# ==============================================================================

class NotificationTemplate(TenantScopedModel):
    """
    Templates for different notification events
    """
    CHANNEL_CHOICES = [
        ('in_app', 'In-App'),
        ('email', 'Email'),
        ('sms', 'SMS'),
        ('push', 'Push Notification'),
    ]

    EVENT_CHOICES = [
        # Request events
        ('request_submitted', 'Request Submitted'),
        ('request_approved', 'Request Approved'),
        ('request_rejected', 'Request Rejected'),
        ('request_pending_approval', 'Request Pending Your Approval'),
        ('request_pending_clearance', 'Request Pending Your Clearance'),
        ('request_completed', 'Request Completed'),
        ('request_cancelled', 'Request Cancelled'),
        ('request_bypassed', 'Request Bypassed'),

        # Clearance events
        ('clearance_granted', 'Clearance Granted'),
        ('clearance_denied', 'Clearance Denied'),
        ('clearance_pending', 'Clearance Pending'),

        # Payment events
        ('payment_pending', 'Payment Pending'),
        ('payment_completed', 'Payment Completed'),
        ('payment_failed', 'Payment Failed'),

        # General events
        ('announcement', 'Announcement'),
        ('reminder', 'Reminder'),
        ('system_alert', 'System Alert'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    name = models.CharField(max_length=100)
    slug = models.SlugField()
    event_type = models.CharField(max_length=50, choices=EVENT_CHOICES)
    channel = models.CharField(max_length=20, choices=CHANNEL_CHOICES)

    # Template content (supports placeholders like {{user_name}}, {{request_number}})
    subject = models.CharField(
        max_length=255,
        blank=True,
        help_text="Subject line (for email/push)"
    )
    body = models.TextField(
        help_text="Template body with placeholders like {{user_name}}, {{request_number}}"
    )

    # For SMS (shorter version)
    sms_body = models.CharField(
        max_length=160,
        blank=True,
        help_text="Short SMS version (max 160 chars)"
    )

    # Metadata
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['event_type', 'channel']
        unique_together = [['organization', 'event_type', 'channel'], ['organization', 'slug']]
        indexes = [
            models.Index(fields=['event_type', 'channel', 'is_active']),
            models.Index(fields=['slug']),
        ]

    def __str__(self):
        return f"{self.name} ({self.get_channel_display()})"


# ==============================================================================
# NOTIFICATION PREFERENCES
# ==============================================================================

class NotificationPreference(models.Model):
    """
    User preferences for receiving notifications
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='notification_preferences'
    )

    # Channel preferences
    in_app_enabled = models.BooleanField(default=True)
    email_enabled = models.BooleanField(default=True)
    sms_enabled = models.BooleanField(default=False)
    push_enabled = models.BooleanField(default=True)

    # Contact details for notifications
    notification_email = models.EmailField(
        blank=True,
        help_text="Email for notifications (uses account email if blank)"
    )
    notification_phone = models.CharField(
        max_length=20,
        blank=True,
        help_text="Phone number for SMS notifications"
    )

    # Frequency preferences
    email_frequency = models.CharField(
        max_length=20,
        choices=[
            ('immediate', 'Immediate'),
            ('daily_digest', 'Daily Digest'),
            ('weekly_digest', 'Weekly Digest'),
        ],
        default='immediate'
    )

    # Quiet hours (no notifications during this time)
    quiet_hours_enabled = models.BooleanField(default=False)
    quiet_hours_start = models.TimeField(null=True, blank=True)
    quiet_hours_end = models.TimeField(null=True, blank=True)

    # Event-specific preferences (JSON: { "event_type": { "in_app": true, "email": false, ... } })
    event_preferences = models.JSONField(
        default=dict,
        help_text="Fine-grained control over which events trigger which channels"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['user']),
        ]

    def __str__(self):
        return f"Notification preferences for {self.user.username}"

    def is_channel_enabled(self, channel, event_type=None):
        """
        Check if a channel is enabled for the user, optionally for a specific event
        """
        # Check event-specific preference first
        if event_type and event_type in self.event_preferences:
            event_pref = self.event_preferences[event_type]
            if channel in event_pref:
                return event_pref[channel]

        # Fall back to global preference
        channel_map = {
            'in_app': self.in_app_enabled,
            'email': self.email_enabled,
            'sms': self.sms_enabled,
            'push': self.push_enabled,
        }
        return channel_map.get(channel, False)


# ==============================================================================
# NOTIFICATIONS
# ==============================================================================

class Notification(models.Model):
    """
    Individual notifications sent to users
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('sent', 'Sent'),
        ('delivered', 'Delivered'),
        ('read', 'Read'),
        ('failed', 'Failed'),
    ]

    PRIORITY_CHOICES = [
        ('low', 'Low'),
        ('normal', 'Normal'),
        ('high', 'High'),
        ('urgent', 'Urgent'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Recipient
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='notifications'
    )

    # Notification content
    title = models.CharField(max_length=255)
    body = models.TextField()
    channel = models.CharField(
        max_length=20,
        choices=[
            ('in_app', 'In-App'),
            ('email', 'Email'),
            ('sms', 'SMS'),
            ('push', 'Push Notification'),
        ]
    )

    # Event information
    event_type = models.CharField(max_length=50, blank=True)
    template = models.ForeignKey(
        NotificationTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='notifications'
    )

    # Related object (for deep linking)
    related_model = models.CharField(
        max_length=100,
        blank=True,
        help_text="Model name (e.g., 'workflows.Request')"
    )
    related_object_id = models.UUIDField(
        null=True,
        blank=True,
        help_text="UUID of the related object"
    )

    # Status and tracking
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default='normal')

    # Delivery tracking
    sent_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)

    # For email/SMS
    delivery_response = models.TextField(
        blank=True,
        help_text="Response from email/SMS provider"
    )
    retry_count = models.IntegerField(default=0)
    last_error = models.TextField(blank=True)

    # Scheduling
    scheduled_for = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Schedule notification for later"
    )

    # Metadata
    metadata = models.JSONField(
        default=dict,
        help_text="Additional context data"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'status', '-created_at']),
            models.Index(fields=['user', 'channel', 'status']),
            models.Index(fields=['status', 'scheduled_for']),
            models.Index(fields=['related_model', 'related_object_id']),
        ]

    def __str__(self):
        return f"{self.title} - {self.user.username} ({self.status})"

    def mark_as_read(self):
        """Mark notification as read"""
        from django.utils import timezone
        if not self.read_at:
            self.status = 'read'
            self.read_at = timezone.now()
            self.save(update_fields=['status', 'read_at', 'updated_at'])


# ==============================================================================
# NOTIFICATION BATCH (FOR BULK NOTIFICATIONS)
# ==============================================================================

class NotificationBatch(TenantScopedModel):
    """
    Batch of notifications for bulk sends (e.g., announcements)
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)

    # Batch content
    title = models.CharField(max_length=255)
    body = models.TextField()
    channel = models.CharField(
        max_length=20,
        choices=[
            ('in_app', 'In-App'),
            ('email', 'Email'),
            ('sms', 'SMS'),
            ('push', 'Push Notification'),
        ]
    )

    # Target audience (JSON filter criteria)
    target_criteria = models.JSONField(
        default=dict,
        help_text="Filter criteria for recipients (e.g., {'role': 'parent', 'class': '10A'})"
    )

    # Status
    status = models.CharField(
        max_length=20,
        choices=[
            ('draft', 'Draft'),
            ('scheduled', 'Scheduled'),
            ('processing', 'Processing'),
            ('completed', 'Completed'),
            ('failed', 'Failed'),
        ],
        default='draft'
    )

    # Stats
    total_recipients = models.IntegerField(default=0)
    sent_count = models.IntegerField(default=0)
    delivered_count = models.IntegerField(default=0)
    failed_count = models.IntegerField(default=0)

    # Scheduling
    scheduled_for = models.DateTimeField(null=True, blank=True)

    # Tracking
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    # Creator
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='notification_batches'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name_plural = "Notification batches"
        indexes = [
            models.Index(fields=['status', 'scheduled_for']),
        ]

    def __str__(self):
        return f"{self.name} ({self.status})"


# ==============================================================================
# DEVICE TOKEN (FCM Push Notifications)
# ==============================================================================

class DeviceToken(models.Model):
    """
    FCM Device tokens for push notifications (FR53-FR58)

    Stores device tokens for sending push notifications via Firebase Cloud Messaging.
    Supports multiple devices per user and automatic token cleanup.
    """
    PLATFORM_CHOICES = [
        ('android', 'Android'),
        ('ios', 'iOS'),
        ('web', 'Web'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='device_tokens'
    )

    # FCM token (can be up to 4KB)
    token = models.TextField(
        unique=True,
        help_text="Firebase Cloud Messaging device token"
    )

    # Device information
    platform = models.CharField(
        max_length=10,
        choices=PLATFORM_CHOICES,
        default='android'
    )
    device_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="Unique device identifier"
    )
    device_name = models.CharField(
        max_length=255,
        blank=True,
        help_text="Device name or model"
    )
    app_version = models.CharField(
        max_length=50,
        blank=True,
        help_text="App version that registered the token"
    )

    # Token status
    is_active = models.BooleanField(
        default=True,
        help_text="Set to False when token is invalid/unregistered"
    )
    last_used_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Last time a notification was successfully sent to this token"
    )
    failure_count = models.IntegerField(
        default=0,
        help_text="Number of consecutive send failures"
    )
    last_error = models.TextField(
        blank=True,
        help_text="Last error message from FCM"
    )

    # Topic subscriptions (JSON list of subscribed topics)
    subscribed_topics = models.JSONField(
        default=list,
        help_text="List of FCM topics this device is subscribed to"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'is_active']),
            models.Index(fields=['platform', 'is_active']),
            models.Index(fields=['token']),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.platform} ({self.device_name or 'Unknown'})"

    def mark_as_invalid(self, error_message=""):
        """Mark token as invalid (unregistered from FCM)"""
        self.is_active = False
        self.last_error = error_message
        self.save(update_fields=['is_active', 'last_error', 'updated_at'])

    def record_success(self):
        """Record successful notification send"""
        from django.utils import timezone
        self.last_used_at = timezone.now()
        self.failure_count = 0
        self.last_error = ""
        self.save(update_fields=['last_used_at', 'failure_count', 'last_error', 'updated_at'])

    def record_failure(self, error_message=""):
        """Record failed notification send"""
        self.failure_count += 1
        self.last_error = error_message

        # Deactivate after 3 consecutive failures
        if self.failure_count >= 3:
            self.is_active = False

        self.save(update_fields=['failure_count', 'last_error', 'is_active', 'updated_at'])


# ==============================================================================
# BUS NOTIFICATION PREFERENCES (FR104)
# ==============================================================================

class BusNotificationPreference(models.Model):
    """
    User preferences for bus tracking notifications (FR104)

    Parents can configure when they want to be notified about bus movements:
    - Arrival at student's stop
    - Departure from student's stop
    - Delays or route changes
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='bus_notification_preferences'
    )

    # If user has multiple students, preferences can be per-student
    student = models.ForeignKey(
        'academics.Student',
        on_delete=models.CASCADE,
        related_name='bus_notification_preferences',
        null=True,
        blank=True,
        help_text="Specific student (if user has multiple children)"
    )

    # Notification toggles
    notify_on_arrival = models.BooleanField(
        default=True,
        help_text="Notify when bus arrives at student's stop"
    )
    notify_on_departure = models.BooleanField(
        default=False,
        help_text="Notify when bus departs from student's stop"
    )
    notify_on_delay = models.BooleanField(
        default=True,
        help_text="Notify if bus is significantly delayed"
    )
    notify_on_route_change = models.BooleanField(
        default=True,
        help_text="Notify if route or schedule changes"
    )

    # Advanced settings
    notify_via_push = models.BooleanField(
        default=True,
        help_text="Send push notifications"
    )
    notify_via_sms = models.BooleanField(
        default=False,
        help_text="Send SMS notifications (if phone configured)"
    )

    # Timing preferences
    advance_notice_minutes = models.PositiveIntegerField(
        default=5,
        help_text="Notify X minutes before bus arrival (0-30)"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        unique_together = [['user', 'student']]
        indexes = [
            models.Index(fields=['user', 'student']),
        ]

    def __str__(self):
        if self.student:
            return f"Bus notifications for {self.user.username} - {self.student.full_name}"
        return f"Bus notifications for {self.user.username}"


# ==============================================================================
# HELPER FUNCTIONS
# ==============================================================================

def create_notification(
    user,
    title,
    body,
    channel='in_app',
    event_type='',
    related_model='',
    related_object_id=None,
    priority='normal',
    metadata=None
):
    """
    Helper function to create a notification
    """
    # Check user preferences
    if hasattr(user, 'notification_preferences'):
        prefs = user.notification_preferences
        if not prefs.is_channel_enabled(channel, event_type):
            return None

    notification = Notification.objects.create(
        user=user,
        title=title,
        body=body,
        channel=channel,
        event_type=event_type,
        related_model=related_model,
        related_object_id=related_object_id,
        priority=priority,
        metadata=metadata or {},
        status='pending'
    )

    # For in-app notifications, mark as sent immediately
    if channel == 'in_app':
        from django.utils import timezone
        notification.status = 'sent'
        notification.sent_at = timezone.now()
        notification.save(update_fields=['status', 'sent_at'])
        # Mirror to the user's phone (no-op if push is not configured; never raises)
        try:
            from .push import send_push
            profile = getattr(user, 'profile', None)
            send_push(
                [user], title, body,
                {'event_type': event_type, 'related_model': related_model,
                 'related_object_id': related_object_id or ''},
                organization=getattr(profile, 'organization', None),
            )
        except Exception:
            pass

    return notification


# ==============================================================================
# WHATSAPP MODELS (FR114-FR117)
# ==============================================================================

class WhatsAppTemplate(TenantScopedModel):
    """
    WhatsApp message templates (must be pre-approved by Meta)

    FR115: Template message support for standard notifications
    """
    CATEGORY_CHOICES = [
        ('marketing', 'Marketing'),
        ('utility', 'Utility'),
        ('authentication', 'Authentication'),
    ]

    STATUS_CHOICES = [
        ('pending', 'Pending Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    name = models.CharField(
        max_length=100,
        help_text="Template name (lowercase, underscores only), unique per school"
    )
    template_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="WhatsApp template ID from Meta"
    )

    category = models.CharField(
        max_length=20,
        choices=CATEGORY_CHOICES,
        default='utility'
    )

    language_code = models.CharField(
        max_length=10,
        default='en',
        help_text="Language code (e.g., 'en', 'hi', 'es')"
    )

    # Template content
    header = models.CharField(
        max_length=60,
        blank=True,
        help_text="Template header (max 60 chars)"
    )
    body = models.TextField(
        help_text="Template body with variables like {{1}}, {{2}}"
    )
    footer = models.CharField(
        max_length=60,
        blank=True,
        help_text="Template footer (max 60 chars)"
    )

    # Variables (JSON list)
    variables = models.JSONField(
        default=list,
        help_text="List of variable names in order: ['student_name', 'date', 'amount']"
    )

    # Button actions (JSON)
    buttons = models.JSONField(
        default=list,
        blank=True,
        help_text="List of button configurations"
    )

    # Status
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )

    # Metadata
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        unique_together = [['organization', 'name']]
        indexes = [
            models.Index(fields=['status', 'is_active']),
            models.Index(fields=['category']),
        ]

    def __str__(self):
        return f"{self.name} ({self.get_category_display()})"


class WhatsAppMessage(TenantScopedModel):
    """
    WhatsApp messages sent via Business API

    FR114: Send WhatsApp notifications
    FR117: Delivery status tracking
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('sent', 'Sent'),
        ('delivered', 'Delivered'),
        ('read', 'Read'),
        ('failed', 'Failed'),
    ]

    MESSAGE_TYPE_CHOICES = [
        ('template', 'Template Message'),
        ('text', 'Text Message'),
        ('image', 'Image'),
        ('video', 'Video'),
        ('document', 'Document'),
        ('audio', 'Audio'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Recipient
    recipient_phone = models.CharField(
        max_length=20,
        help_text="Recipient phone number with country code"
    )
    recipient_name = models.CharField(
        max_length=255,
        blank=True,
        help_text="Recipient name for reference"
    )

    # Link to user (if available)
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='whatsapp_messages'
    )

    # Message content
    message_type = models.CharField(
        max_length=20,
        choices=MESSAGE_TYPE_CHOICES,
        default='template'
    )

    template = models.ForeignKey(
        WhatsAppTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='messages'
    )

    message_content = models.TextField(
        blank=True,
        help_text="Final message content or template parameters"
    )

    # Media (for image, video, document, audio)
    media_url = models.URLField(blank=True, max_length=500)
    media_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="WhatsApp media ID"
    )
    media_caption = models.TextField(blank=True)

    # Status tracking
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )

    # WhatsApp message ID
    whatsapp_message_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="Message ID from WhatsApp API"
    )

    # Delivery tracking
    sent_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)

    # Error tracking
    error_message = models.TextField(blank=True)
    error_code = models.CharField(max_length=50, blank=True)
    retry_count = models.IntegerField(default=0)

    # API response
    api_response = models.JSONField(
        default=dict,
        help_text="Full API response from WhatsApp"
    )

    # Metadata
    event_type = models.CharField(
        max_length=50,
        blank=True,
        help_text="Event that triggered this message (e.g., 'fee_reminder', 'attendance_alert')"
    )
    metadata = models.JSONField(
        default=dict,
        help_text="Additional context data"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['recipient_phone', '-created_at']),
            models.Index(fields=['status', '-created_at']),
            models.Index(fields=['whatsapp_message_id']),
            models.Index(fields=['event_type', '-created_at']),
        ]

    def __str__(self):
        return f"WhatsApp to {self.recipient_phone} - {self.status}"

    def mark_as_sent(self, whatsapp_message_id: str, api_response: dict = None):
        """Mark message as sent"""
        from django.utils import timezone
        if not self._can_advance_to('sent'):
            return
        self.status = 'sent'
        self.whatsapp_message_id = whatsapp_message_id
        self.sent_at = timezone.now()
        if api_response:
            self.api_response = api_response
        self.save(update_fields=['status', 'whatsapp_message_id', 'sent_at', 'api_response', 'updated_at'])

    # Delivery progresses pending -> sent -> delivered -> read; late or
    # out-of-order webhook events must never move a message backwards.
    STATUS_RANK = {'pending': 0, 'sent': 1, 'delivered': 2, 'read': 3}

    def _can_advance_to(self, new_status):
        if self.status == 'failed':
            return False
        return self.STATUS_RANK.get(new_status, -1) > self.STATUS_RANK.get(self.status, -1)

    def mark_as_delivered(self):
        """Mark message as delivered"""
        from django.utils import timezone
        if not self._can_advance_to('delivered'):
            return
        self.status = 'delivered'
        self.delivered_at = timezone.now()
        self.save(update_fields=['status', 'delivered_at', 'updated_at'])

    def mark_as_read(self):
        """Mark message as read"""
        from django.utils import timezone
        if not self._can_advance_to('read'):
            return
        self.status = 'read'
        self.read_at = timezone.now()
        self.save(update_fields=['status', 'read_at', 'updated_at'])

    def mark_as_failed(self, error_message: str, error_code: str = ''):
        """Mark message as failed"""
        from django.utils import timezone
        if self.status in ('delivered', 'read'):
            return  # already reached the recipient; a late failure event is noise
        self.status = 'failed'
        self.failed_at = timezone.now()
        self.error_message = error_message
        self.error_code = error_code
        self.save(update_fields=['status', 'failed_at', 'error_message', 'error_code', 'updated_at'])


def _request_organization(request_obj):
    """The school a workflow request belongs to (via whoever submitted it)."""
    organization = getattr(request_obj, 'organization', None)
    if organization is not None:
        return organization
    profile = getattr(getattr(request_obj, 'submitted_by', None), 'profile', None)
    return getattr(profile, 'organization', None)


def send_request_notification(request_obj, event_type, recipient_users=None):
    """
    Send notifications for request events to relevant users
    """
    from django.utils import timezone

    notifications = []

    # Determine recipients based on event type
    if recipient_users is None:
        recipient_users = []

        if event_type in ['request_submitted', 'request_pending_approval', 'request_pending_clearance']:
            # Always notify super_admin and school_admin for new requests
            from accounts.models import UserProfile
            organization = _request_organization(request_obj)
            school_profiles = UserProfile.objects.filter(organization=organization) if organization else UserProfile.objects.none()
            admin_profiles = school_profiles.filter(role='school_admin')
            recipient_users = list(set([p.user for p in admin_profiles]))

            # Also notify next approver(s) if there's an approval workflow
            if event_type == 'request_pending_approval' and request_obj.current_step:
                step = request_obj.current_step
                if step.approver_type == 'role':
                    # Get all users with this role
                    profiles = school_profiles.filter(role=step.approver_role)
                    role_users = [p.user for p in profiles]
                    recipient_users = list(set(recipient_users + role_users))
                elif step.approver_user and step.approver_user not in recipient_users:
                    recipient_users.append(step.approver_user)

            # Notify clearance staff if pending clearance
            if event_type == 'request_pending_clearance':
                from workflows.models import ClearanceType
                clearance_types = ClearanceType.objects.filter(is_active=True)
                for ct in clearance_types:
                    profiles = school_profiles.filter(role=ct.clearance_role)
                    clearance_users = [p.user for p in profiles]
                    recipient_users = list(set(recipient_users + clearance_users))

        elif event_type in ['request_approved', 'request_rejected', 'request_completed', 'request_bypassed']:
            # Notify the requester
            recipient_users = [request_obj.submitted_by]

    # Create notifications for each recipient
    for user in recipient_users:
        title_map = {
            'request_submitted': f"New Request: {request_obj.request_number}",
            'request_approved': f"Request Approved: {request_obj.request_number}",
            'request_rejected': f"Request Rejected: {request_obj.request_number}",
            'request_pending_approval': f"Pending Approval: {request_obj.request_number}",
            'request_pending_clearance': f"Pending Clearance: {request_obj.request_number}",
            'request_completed': f"Request Completed: {request_obj.request_number}",
            'request_bypassed': f"Request Bypassed: {request_obj.request_number}",
        }

        body_map = {
            'request_submitted': f"A new {request_obj.request_type.name} request has been submitted by {request_obj.submitted_by.get_full_name() or request_obj.submitted_by.username}.",
            'request_approved': f"Your {request_obj.request_type.name} request has been approved.",
            'request_rejected': f"Your {request_obj.request_type.name} request has been rejected.",
            'request_pending_approval': f"A {request_obj.request_type.name} request from {request_obj.submitted_by.get_full_name() or request_obj.submitted_by.username} is pending approval.",
            'request_pending_clearance': f"A {request_obj.request_type.name} request from {request_obj.submitted_by.get_full_name() or request_obj.submitted_by.username} requires clearance.",
            'request_completed': f"Your {request_obj.request_type.name} request has been completed.",
            'request_bypassed': f"Your {request_obj.request_type.name} request has been approved (bypassed by admin).",
        }

        notification = create_notification(
            user=user,
            title=title_map.get(event_type, f"Request Update: {request_obj.request_number}"),
            body=body_map.get(event_type, f"Update on {request_obj.request_type.name} request."),
            channel='in_app',
            event_type=event_type,
            related_model='workflows.Request',
            related_object_id=request_obj.id,
            metadata={
                'request_number': request_obj.request_number,
                'request_type': request_obj.request_type.slug,
                'status': request_obj.status,
            }
        )

        if notification:
            notifications.append(notification)

    return notifications


# Notification Hub models (Wave 1) live in models_hub.py; import so Django registers them.
from .models_hub import (  # noqa: E402,F401
    CallTask, ChannelConsent, GuardianNotificationPreference, HubSettings, NotificationDelivery,
    MessageTemplateMap, NotificationEvent, NotificationPolicy, SchoolHours, UsageLedger, WorkerLock, record_usage,
)
