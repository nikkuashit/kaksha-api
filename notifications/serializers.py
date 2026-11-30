"""
Notifications Serializers

Serializers for notification templates, preferences, and notifications.
"""

from rest_framework import serializers
from django.contrib.auth.models import User
from tenants.mixins import ensure_same_organization
from .models import (
    NotificationTemplate,
    NotificationPreference,
    Notification,
    NotificationBatch,
    DeviceToken,
    BusNotificationPreference,
    WhatsAppTemplate,
    WhatsAppMessage,
)


# ==============================================================================
# NOTIFICATION TEMPLATE SERIALIZERS
# ==============================================================================

class NotificationTemplateSerializer(serializers.ModelSerializer):
    channel_display = serializers.CharField(source='get_channel_display', read_only=True)
    event_type_display = serializers.SerializerMethodField()

    class Meta:
        model = NotificationTemplate
        fields = [
            'id', 'name', 'slug', 'event_type', 'event_type_display',
            'channel', 'channel_display', 'subject', 'body', 'sms_body',
            'description', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']

    def get_event_type_display(self, obj):
        return dict(NotificationTemplate.EVENT_CHOICES).get(obj.event_type, obj.event_type)

    def validate(self, attrs):
        # slug and (event_type, channel) are unique per school; the school is
        # set by the view so DRF can't check the model constraint itself.
        organization = getattr(self.context.get('request'), 'organization', None)
        if organization is not None:
            qs = NotificationTemplate.all_objects.filter(organization=organization)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            slug = attrs.get('slug', getattr(self.instance, 'slug', None))
            event_type = attrs.get('event_type', getattr(self.instance, 'event_type', None))
            channel = attrs.get('channel', getattr(self.instance, 'channel', None))
            if slug and qs.filter(slug=slug).exists():
                raise serializers.ValidationError({'slug': 'A template with this slug already exists.'})
            if event_type and channel and qs.filter(event_type=event_type, channel=channel).exists():
                raise serializers.ValidationError('A template for this event and channel already exists.')
        return attrs


# ==============================================================================
# NOTIFICATION PREFERENCE SERIALIZERS
# ==============================================================================

class NotificationPreferenceSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', read_only=True)
    email_frequency_display = serializers.CharField(source='get_email_frequency_display', read_only=True)

    class Meta:
        model = NotificationPreference
        fields = [
            'id', 'user', 'username',
            'in_app_enabled', 'email_enabled', 'sms_enabled', 'push_enabled',
            'notification_email', 'notification_phone',
            'email_frequency', 'email_frequency_display',
            'quiet_hours_enabled', 'quiet_hours_start', 'quiet_hours_end',
            'event_preferences',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['user', 'created_at', 'updated_at']


class NotificationPreferenceUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating notification preferences"""
    class Meta:
        model = NotificationPreference
        fields = [
            'in_app_enabled', 'email_enabled', 'sms_enabled', 'push_enabled',
            'notification_email', 'notification_phone',
            'email_frequency',
            'quiet_hours_enabled', 'quiet_hours_start', 'quiet_hours_end',
            'event_preferences'
        ]


# ==============================================================================
# NOTIFICATION SERIALIZERS
# ==============================================================================

class NotificationListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing notifications"""
    channel_display = serializers.CharField(source='get_channel_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    priority_display = serializers.CharField(source='get_priority_display', read_only=True)
    is_read = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = [
            'id', 'title', 'body', 'channel', 'channel_display',
            'event_type', 'related_model', 'related_object_id',
            'status', 'status_display', 'priority', 'priority_display',
            'is_read', 'read_at', 'created_at'
        ]

    def get_is_read(self, obj):
        return obj.read_at is not None


class NotificationDetailSerializer(serializers.ModelSerializer):
    """Detailed notification serializer"""
    channel_display = serializers.CharField(source='get_channel_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    priority_display = serializers.CharField(source='get_priority_display', read_only=True)
    is_read = serializers.SerializerMethodField()
    template_name = serializers.CharField(source='template.name', read_only=True, allow_null=True)

    class Meta:
        model = Notification
        fields = [
            'id', 'user', 'title', 'body', 'channel', 'channel_display',
            'event_type', 'template', 'template_name',
            'related_model', 'related_object_id',
            'status', 'status_display', 'priority', 'priority_display',
            'sent_at', 'delivered_at', 'read_at', 'is_read',
            'scheduled_for', 'metadata',
            'created_at', 'updated_at'
        ]

    def get_is_read(self, obj):
        return obj.read_at is not None


class NotificationMarkReadSerializer(serializers.Serializer):
    """Serializer for marking notifications as read"""
    notification_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        help_text="List of notification IDs to mark as read. If empty, marks all as read."
    )


# ==============================================================================
# NOTIFICATION BATCH SERIALIZERS
# ==============================================================================

class NotificationBatchListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing batches"""
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    channel_display = serializers.CharField(source='get_channel_display', read_only=True)
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = NotificationBatch
        fields = [
            'id', 'name', 'title', 'channel', 'channel_display',
            'status', 'status_display',
            'total_recipients', 'sent_count', 'delivered_count', 'failed_count',
            'scheduled_for', 'created_by', 'created_by_name',
            'created_at'
        ]

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None


class NotificationBatchDetailSerializer(serializers.ModelSerializer):
    """Detailed batch serializer"""
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    channel_display = serializers.CharField(source='get_channel_display', read_only=True)
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = NotificationBatch
        fields = [
            'id', 'name', 'description', 'title', 'body',
            'channel', 'channel_display',
            'target_criteria', 'status', 'status_display',
            'total_recipients', 'sent_count', 'delivered_count', 'failed_count',
            'scheduled_for', 'started_at', 'completed_at',
            'created_by', 'created_by_name',
            'created_at', 'updated_at'
        ]

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None


class NotificationBatchCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating notification batches"""
    class Meta:
        model = NotificationBatch
        fields = [
            'name', 'description', 'title', 'body', 'channel',
            'target_criteria', 'scheduled_for'
        ]

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)


# ==============================================================================
# DEVICE TOKEN SERIALIZERS (FCM Push Notifications)
# ==============================================================================

class DeviceTokenSerializer(serializers.ModelSerializer):
    """Serializer for device token registration and management"""
    username = serializers.CharField(source='user.username', read_only=True)
    platform_display = serializers.CharField(source='get_platform_display', read_only=True)

    class Meta:
        model = DeviceToken
        fields = [
            'id', 'user', 'username', 'token', 'platform', 'platform_display',
            'device_id', 'device_name', 'app_version', 'is_active',
            'last_used_at', 'failure_count', 'subscribed_topics',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'user', 'is_active', 'last_used_at', 'failure_count',
            'subscribed_topics', 'created_at', 'updated_at'
        ]


class DeviceTokenRegisterSerializer(serializers.Serializer):
    """Serializer for registering a new device token"""
    token = serializers.CharField(
        max_length=4096,
        help_text="FCM device token"
    )
    platform = serializers.ChoiceField(
        choices=DeviceToken.PLATFORM_CHOICES,
        default='android'
    )
    device_id = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True
    )
    device_name = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True
    )
    app_version = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True
    )

    def create(self, validated_data):
        user = self.context['request'].user
        token = validated_data['token']

        # Update existing token if it exists (token might be reassigned to new user)
        device_token, created = DeviceToken.objects.update_or_create(
            token=token,
            defaults={
                'user': user,
                'platform': validated_data.get('platform', 'android'),
                'device_id': validated_data.get('device_id', ''),
                'device_name': validated_data.get('device_name', ''),
                'app_version': validated_data.get('app_version', ''),
                'is_active': True,
                'failure_count': 0,
                'last_error': '',
            }
        )
        return device_token


class DeviceTokenUnregisterSerializer(serializers.Serializer):
    """Serializer for unregistering a device token"""
    token = serializers.CharField(
        max_length=4096,
        help_text="FCM device token to unregister"
    )


class TopicSubscriptionSerializer(serializers.Serializer):
    """Serializer for subscribing/unsubscribing from FCM topics"""
    topic = serializers.CharField(
        max_length=100,
        help_text="FCM topic name (e.g., 'all_parents', 'class_<section id>')"
    )
    action = serializers.ChoiceField(
        choices=[('subscribe', 'Subscribe'), ('unsubscribe', 'Unsubscribe')],
        default='subscribe'
    )

    def validate_topic(self, value):
        from .targets import TOPIC_RE
        if not TOPIC_RE.match(value):
            raise serializers.ValidationError('Invalid topic name.')
        return value


class SendPushNotificationSerializer(serializers.Serializer):
    """Serializer for sending push notifications (admin only)"""
    title = serializers.CharField(max_length=255)
    body = serializers.CharField(max_length=4096)
    data = serializers.JSONField(required=False, default=dict)
    priority = serializers.ChoiceField(
        choices=[('high', 'High'), ('normal', 'Normal')],
        default='high'
    )

    # Target options (at least one required)
    user_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        help_text="Send to specific users by ID"
    )
    topic = serializers.CharField(
        max_length=100,
        required=False,
        help_text="Send to an FCM topic"
    )
    role = serializers.ChoiceField(
        choices=['school_admin', 'school_staff', 'parent', 'student', 'driver'],
        required=False,
        help_text="Send to all users of this school with this role"
    )
    class_id = serializers.UUIDField(
        required=False,
        help_text="Send to all parents of students in this class"
    )

    def validate(self, attrs):
        # At least one target must be specified
        if not any([
            attrs.get('user_ids'),
            attrs.get('topic'),
            attrs.get('role'),
            attrs.get('class_id'),
        ]):
            raise serializers.ValidationError(
                "At least one target (user_ids, topic, role, or class_id) must be specified"
            )
        return attrs


# ==============================================================================
# BUS NOTIFICATION PREFERENCE SERIALIZERS (FR104)
# ==============================================================================

class BusNotificationPreferenceSerializer(serializers.ModelSerializer):
    """Serializer for bus tracking notification preferences"""
    username = serializers.CharField(source='user.username', read_only=True)
    student_name = serializers.SerializerMethodField()

    class Meta:
        model = BusNotificationPreference
        fields = [
            'id', 'user', 'username', 'student', 'student_name',
            'notify_on_arrival', 'notify_on_departure', 'notify_on_delay',
            'notify_on_route_change', 'notify_via_push', 'notify_via_sms',
            'advance_notice_minutes',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['user', 'created_at', 'updated_at']

    def get_student_name(self, obj):
        if obj.student:
            return obj.student.full_name
        return None

    def validate_student(self, value):
        _validate_bus_student(self, value)
        return value


class BusNotificationPreferenceUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating bus notification preferences"""
    class Meta:
        model = BusNotificationPreference
        fields = [
            'student', 'notify_on_arrival', 'notify_on_departure',
            'notify_on_delay', 'notify_on_route_change',
            'notify_via_push', 'notify_via_sms', 'advance_notice_minutes'
        ]

    def validate_student(self, value):
        _validate_bus_student(self, value)
        return value

    def validate_advance_notice_minutes(self, value):
        if value < 0 or value > 30:
            raise serializers.ValidationError("Advance notice must be between 0 and 30 minutes")
        return value


def _validate_bus_student(serializer, student):
    """Parents/students may only set preferences for their own child /
    themselves; anyone else only for students of their own school."""
    if student is None:
        return
    from accounts.permissions import get_role
    from fees.access import linked_students
    request = serializer.context.get('request')
    if request is None:
        return
    if get_role(request.user) in ('parent', 'student'):
        if not linked_students(request.user).filter(pk=student.pk).exists():
            raise serializers.ValidationError(
                {'student': 'You do not have access to this student.'}
            )
    else:
        ensure_same_organization(request, student)
