"""
WhatsApp Serializers (FR114-FR117)

Serializers for WhatsApp templates and messages.
IMPORTANT: These should be appended to notifications/serializers.py
"""

import re

from rest_framework import serializers
from tenants.mixins import scope_by_organization
from .models import WhatsAppTemplate, WhatsAppMessage


# ==============================================================================
# WHATSAPP SERIALIZERS (FR114-FR117)
# ==============================================================================

PHONE_RE = re.compile(r'^[1-9]\d{7,14}$')


def normalize_phone(value):
    """Digits-only international number (country code, no '+'), or raise."""
    cleaned = re.sub(r'[\s\-]', '', str(value))
    if cleaned.startswith('+'):
        cleaned = cleaned[1:]
    if not PHONE_RE.match(cleaned):
        raise serializers.ValidationError(
            'Enter a valid phone number with country code, e.g. 919876543210.'
        )
    return cleaned


def _scoped_templates(serializer):
    request = serializer.context.get('request')
    qs = WhatsAppTemplate.objects.all()
    if request is not None:
        qs = scope_by_organization(qs, request)
    return qs

class WhatsAppTemplateSerializer(serializers.ModelSerializer):
    """Serializer for WhatsApp message templates"""
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    message_count = serializers.SerializerMethodField()

    class Meta:
        model = WhatsAppTemplate
        fields = [
            'id', 'name', 'template_id', 'category', 'category_display',
            'language_code', 'header', 'body', 'footer', 'variables',
            'buttons', 'status', 'status_display', 'description',
            'is_active', 'message_count', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']

    def validate(self, attrs):
        organization = getattr(self.context.get('request'), 'organization', None)
        name = attrs.get('name')
        if organization is not None and name:
            qs = WhatsAppTemplate.all_objects.filter(organization=organization, name=name)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError({'name': 'A template with this name already exists.'})
        return attrs

    def get_message_count(self, obj):
        """Get count of messages sent using this template"""
        return obj.messages.count()


class WhatsAppMessageListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing WhatsApp messages"""
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    message_type_display = serializers.CharField(source='get_message_type_display', read_only=True)
    template_name = serializers.CharField(source='template.name', read_only=True, allow_null=True)

    class Meta:
        model = WhatsAppMessage
        fields = [
            'id', 'recipient_phone', 'recipient_name', 'message_type',
            'message_type_display', 'template', 'template_name',
            'status', 'status_display', 'whatsapp_message_id',
            'sent_at', 'delivered_at', 'read_at', 'failed_at',
            'error_message', 'event_type', 'created_at'
        ]


class WhatsAppMessageDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for WhatsApp messages"""
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    message_type_display = serializers.CharField(source='get_message_type_display', read_only=True)
    template_name = serializers.CharField(source='template.name', read_only=True, allow_null=True)
    user_name = serializers.SerializerMethodField()

    class Meta:
        model = WhatsAppMessage
        fields = [
            'id', 'recipient_phone', 'recipient_name', 'user', 'user_name',
            'message_type', 'message_type_display', 'template', 'template_name',
            'message_content', 'media_url', 'media_id', 'media_caption',
            'status', 'status_display', 'whatsapp_message_id',
            'sent_at', 'delivered_at', 'read_at', 'failed_at',
            'error_message', 'error_code', 'retry_count', 'api_response',
            'event_type', 'metadata', 'created_at', 'updated_at'
        ]

    def get_user_name(self, obj):
        if obj.user:
            return obj.user.get_full_name() or obj.user.username
        return None


class SendWhatsAppTemplateSerializer(serializers.Serializer):
    """Serializer for sending WhatsApp template messages"""
    template_id = serializers.UUIDField(help_text="WhatsApp template UUID")
    recipient_phone = serializers.CharField(
        max_length=20,
        help_text="Recipient phone number with country code (e.g., 919876543210)"
    )
    recipient_name = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        help_text="Recipient name for reference"
    )
    parameters = serializers.ListField(
        child=serializers.CharField(max_length=500),
        required=False,
        default=list,
        help_text="List of parameter values to fill in template variables"
    )
    event_type = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True,
        help_text="Event type (e.g., 'fee_reminder', 'attendance_alert')"
    )
    metadata = serializers.JSONField(
        required=False,
        default=dict,
        help_text="Additional metadata to store with the message"
    )

    def validate_recipient_phone(self, value):
        return normalize_phone(value)

    def validate_template_id(self, value):
        """Validate that template exists and is active"""
        try:
            template = _scoped_templates(self).get(id=value, is_active=True)
            if template.status != 'approved':
                raise serializers.ValidationError(
                    f"Template '{template.name}' is not approved (status: {template.status})"
                )
        except WhatsAppTemplate.DoesNotExist:
            raise serializers.ValidationError("Template not found or inactive")
        return value


class SendWhatsAppMediaSerializer(serializers.Serializer):
    """Serializer for sending WhatsApp media messages"""
    recipient_phone = serializers.CharField(
        max_length=20,
        help_text="Recipient phone number with country code"
    )
    recipient_name = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True
    )
    media_type = serializers.ChoiceField(
        choices=['image', 'video', 'document', 'audio'],
        help_text="Type of media"
    )
    media_url = serializers.URLField(
        required=False,
        help_text="URL of the media file"
    )
    media_id = serializers.CharField(
        max_length=255,
        required=False,
        help_text="WhatsApp media ID (from upload)"
    )
    caption = serializers.CharField(
        max_length=1024,
        required=False,
        allow_blank=True,
        help_text="Optional caption"
    )
    filename = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        help_text="Filename (for documents)"
    )
    event_type = serializers.CharField(max_length=50, required=False, allow_blank=True)
    metadata = serializers.JSONField(required=False, default=dict)

    def validate_recipient_phone(self, value):
        return normalize_phone(value)

    def validate(self, attrs):
        """Validate that either media_url or media_id is provided"""
        if not attrs.get('media_url') and not attrs.get('media_id'):
            raise serializers.ValidationError(
                "Either media_url or media_id must be provided"
            )
        return attrs


class SendBulkWhatsAppSerializer(serializers.Serializer):
    """Serializer for sending WhatsApp messages to multiple recipients"""
    template_id = serializers.UUIDField(help_text="WhatsApp template UUID")
    recipients = serializers.ListField(
        child=serializers.DictField(),
        help_text="List of recipient dicts with 'phone', 'name', and optional 'parameters'"
    )
    event_type = serializers.CharField(max_length=50, required=False, allow_blank=True)

    def validate_template_id(self, value):
        """Validate that template exists and is active"""
        try:
            template = _scoped_templates(self).get(id=value, is_active=True, status='approved')
        except WhatsAppTemplate.DoesNotExist:
            raise serializers.ValidationError("Template not found, inactive, or not approved")
        return value

    def validate_recipients(self, value):
        """Validate recipient structure"""
        if not value:
            raise serializers.ValidationError("At least one recipient is required")

        for idx, recipient in enumerate(value):
            if 'phone' not in recipient:
                raise serializers.ValidationError(
                    f"Recipient at index {idx} is missing 'phone' field"
                )
            try:
                recipient['phone'] = normalize_phone(recipient['phone'])
            except serializers.ValidationError:
                raise serializers.ValidationError(
                    f"Recipient at index {idx} has an invalid phone number"
                )

        return value


class WhatsAppWebhookSerializer(serializers.Serializer):
    """Serializer for processing WhatsApp webhook data"""
    message_id = serializers.CharField(max_length=255)
    status = serializers.ChoiceField(
        choices=['sent', 'delivered', 'read', 'failed'],
        help_text="Message delivery status"
    )
    error_code = serializers.CharField(max_length=50, required=False, allow_blank=True)
    error_message = serializers.CharField(max_length=500, required=False, allow_blank=True)
    timestamp = serializers.IntegerField(help_text="Unix timestamp")
