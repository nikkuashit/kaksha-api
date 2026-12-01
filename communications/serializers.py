"""
Communications Serializers

Serializers for announcements, circulars, messages, SMS logs, email logs, and PTM system.
"""

import os

from rest_framework import serializers
from django.contrib.auth.models import User

from accounts.permissions import get_role, is_school_admin
from tenants.mixins import ensure_same_organization
from visitors.validators import validate_upload, DOCUMENT_EXTENSIONS
from .models import (
    Announcement, Circular, CircularAcknowledgment, Message, SMSLog, EmailLog,
    PTMEvent, PTMSlot, PTMBooking
)


_AUDIENCE_ROLES = {
    'staff': ['school_admin', 'school_staff'],
    'parents': ['parent'],
    'students': ['student'],
}


def _ack_count(circular):
    return circular.acknowledgments.count()


def _recipient_count(circular):
    """Users in the circular's school that the audience covers."""
    from accounts.models import UserProfile
    if circular.organization_id is None:
        return 0
    qs = UserProfile.objects.filter(organization_id=circular.organization_id)
    roles = _AUDIENCE_ROLES.get(circular.target_audience)
    if roles:
        qs = qs.filter(role__in=roles)
    return qs.count()


def _request(serializer):
    return serializer.context.get('request')


def _user_in_school(request, user):
    """True if `user` has a profile in the request's school."""
    organization = getattr(request, 'organization', None)
    profile = getattr(user, 'profile', None)
    if organization is None or profile is None:
        return False
    return profile.organization_id == organization.id


def parent_student_ids(user):
    """Ids of the students linked to a parent user."""
    profile = getattr(user, 'profile', None)
    record = getattr(profile, 'parent_record', None) if profile else None
    if record is None:
        return set()
    return set(record.students.values_list('id', flat=True))


# ==============================================================================
# ANNOUNCEMENT SERIALIZERS
# ==============================================================================

def _attachment_list(obj, request):
    out = []
    for a in obj.files.all():
        url = a.file.url if a.file else None
        if url and request is not None:
            url = request.build_absolute_uri(url)
        out.append({'id': str(a.id), 'name': a.original_name or os.path.basename(a.file.name),
                    'url': url, 'size': a.size})
    return out


class AnnouncementSerializer(serializers.ModelSerializer):
    """
    Full serializer for Announcement with all fields
    """
    created_by_name = serializers.SerializerMethodField()
    announcement_type_display = serializers.CharField(
        source='get_announcement_type_display',
        read_only=True
    )
    priority_display = serializers.CharField(
        source='get_priority_display',
        read_only=True
    )
    target_audience_display = serializers.CharField(
        source='get_target_audience_display',
        read_only=True
    )
    target_grade_names = serializers.SerializerMethodField()
    attachments = serializers.SerializerMethodField()

    class Meta:
        model = Announcement
        fields = [
            'id', 'title', 'content',
            'announcement_type', 'announcement_type_display',
            'priority', 'priority_display',
            'target_audience', 'target_audience_display',
            'target_grades', 'target_grade_names',
            'attachments',
            'is_published', 'publish_date', 'expiry_date',
            'view_count',
            'created_by', 'created_by_name',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_by', 'view_count', 'created_at', 'updated_at']

    def get_created_by_name(self, obj):
        """Get creator's full name"""
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None

    def get_target_grade_names(self, obj):
        """Get list of target grade names"""
        return [grade.name for grade in obj.target_grades.all()]

    def get_attachments(self, obj):
        return _attachment_list(obj, _request(self))

    def validate_target_grades(self, value):
        request = _request(self)
        if request is not None:
            ensure_same_organization(request, *value)
        return value


class AnnouncementListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for listing announcements
    """
    created_by_name = serializers.SerializerMethodField()
    priority_display = serializers.CharField(source='get_priority_display', read_only=True)
    announcement_type_display = serializers.CharField(
        source='get_announcement_type_display', read_only=True)
    target_audience_display = serializers.CharField(
        source='get_target_audience_display', read_only=True)
    attachments = serializers.SerializerMethodField()

    class Meta:
        model = Announcement
        fields = [
            'id', 'title', 'content', 'announcement_type', 'announcement_type_display',
            'priority', 'priority_display',
            'target_audience', 'target_audience_display',
            'attachments',
            'is_published', 'publish_date', 'expiry_date', 'view_count',
            'created_by_name', 'created_at'
        ]

    def get_attachments(self, obj):
        return _attachment_list(obj, self.context.get('request'))

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None


# ==============================================================================
# CIRCULAR SERIALIZERS
# ==============================================================================

class CircularSerializer(serializers.ModelSerializer):
    """
    Full serializer for Circular with all fields
    """
    created_by_name = serializers.SerializerMethodField()
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    target_audience_display = serializers.CharField(
        source='get_target_audience_display',
        read_only=True
    )

    acknowledgment_count = serializers.SerializerMethodField()
    total_recipients = serializers.SerializerMethodField()

    class Meta:
        model = Circular
        fields = [
            'id', 'title', 'content', 'description', 'circular_number',
            'category', 'category_display',
            'target_audience', 'target_audience_display',
            'pdf_attachment',
            'issue_date', 'expiry_date', 'requires_acknowledgment',
            'acknowledgment_count', 'total_recipients',
            'is_published', 'publish_date',
            'created_by', 'created_by_name',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'circular_number', 'created_by', 'created_at', 'updated_at']

    def get_acknowledgment_count(self, obj):
        return _ack_count(obj)

    def get_total_recipients(self, obj):
        return _recipient_count(obj)

    def validate_pdf_attachment(self, value):
        return validate_upload(value, ('.pdf',))

    def get_created_by_name(self, obj):
        """Get creator's full name"""
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None


class CircularListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for listing circulars
    """
    created_by_name = serializers.SerializerMethodField()
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    target_audience_display = serializers.CharField(
        source='get_target_audience_display', read_only=True)
    acknowledgment_count = serializers.SerializerMethodField()
    total_recipients = serializers.SerializerMethodField()

    class Meta:
        model = Circular
        fields = [
            'id', 'title', 'description', 'circular_number', 'category', 'category_display',
            'target_audience', 'target_audience_display', 'pdf_attachment',
            'issue_date', 'expiry_date', 'requires_acknowledgment',
            'acknowledgment_count', 'total_recipients',
            'is_published', 'publish_date',
            'created_by_name', 'created_at'
        ]

    def get_acknowledgment_count(self, obj):
        return _ack_count(obj)

    def get_total_recipients(self, obj):
        return _recipient_count(obj)

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None


class CircularAcknowledgmentSerializer(serializers.ModelSerializer):
    circular_title = serializers.CharField(source='circular.title', read_only=True)
    user_name = serializers.SerializerMethodField()

    class Meta:
        model = CircularAcknowledgment
        fields = ['id', 'circular', 'circular_title', 'user', 'user_name',
                  'comments', 'acknowledged_at']
        read_only_fields = fields

    def get_user_name(self, obj):
        return obj.user.get_full_name() or obj.user.username


# ==============================================================================
# MESSAGE SERIALIZERS
# ==============================================================================

class MessageSerializer(serializers.ModelSerializer):
    """
    Full serializer for Message
    """
    sender_name = serializers.SerializerMethodField()
    recipient_name = serializers.SerializerMethodField()
    has_replies = serializers.SerializerMethodField()

    class Meta:
        model = Message
        fields = [
            'id', 'sender', 'sender_name', 'recipient', 'recipient_name',
            'subject', 'content',
            'is_read', 'read_at',
            'parent_message', 'has_replies',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'sender', 'is_read', 'read_at', 'created_at', 'updated_at']

    def validate(self, attrs):
        request = _request(self)
        if request is not None:
            recipient = attrs.get('recipient')
            if recipient is not None and not _user_in_school(request, recipient):
                raise serializers.ValidationError({'recipient': 'Recipient is not in your school.'})
            parent = attrs.get('parent_message')
            if parent is not None:
                if request.user.id not in (parent.sender_id, parent.recipient_id):
                    raise serializers.ValidationError({'parent_message': 'Invalid parent message.'})
                ensure_same_organization(request, parent)
        return attrs

    def get_sender_name(self, obj):
        """Get sender's full name"""
        return obj.sender.get_full_name() or obj.sender.username

    def get_recipient_name(self, obj):
        """Get recipient's full name"""
        return obj.recipient.get_full_name() or obj.recipient.username

    def get_has_replies(self, obj):
        """Check if message has replies"""
        return obj.replies.exists()


class MessageListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for listing messages
    """
    sender_name = serializers.SerializerMethodField()
    recipient_name = serializers.SerializerMethodField()

    class Meta:
        model = Message
        fields = [
            'id', 'sender', 'sender_name', 'recipient', 'recipient_name',
            'subject', 'content', 'is_read', 'created_at'
        ]

    def get_sender_name(self, obj):
        return obj.sender.get_full_name() or obj.sender.username

    def get_recipient_name(self, obj):
        return obj.recipient.get_full_name() or obj.recipient.username


class MessageThreadSerializer(serializers.ModelSerializer):
    """
    Serializer for conversation view with threaded replies
    """
    sender_name = serializers.SerializerMethodField()
    recipient_name = serializers.SerializerMethodField()
    replies = serializers.SerializerMethodField()

    class Meta:
        model = Message
        fields = [
            'id', 'sender', 'sender_name', 'recipient', 'recipient_name',
            'subject', 'content',
            'is_read', 'read_at',
            'parent_message', 'replies',
            'created_at', 'updated_at'
        ]

    def get_sender_name(self, obj):
        return obj.sender.get_full_name() or obj.sender.username

    def get_recipient_name(self, obj):
        return obj.recipient.get_full_name() or obj.recipient.username

    def get_replies(self, obj):
        """Get all replies to this message"""
        replies = obj.replies.all().order_by('created_at')
        return MessageSerializer(replies, many=True, context=self.context).data


# ==============================================================================
# SMS LOG SERIALIZERS
# ==============================================================================

class SMSLogSerializer(serializers.ModelSerializer):
    """
    Full serializer for SMS logs
    """
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = SMSLog
        fields = [
            'id', 'recipient_phone', 'message',
            'status', 'status_display',
            'sent_at', 'provider_response', 'template_used',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'status', 'sent_at', 'created_at', 'updated_at']


class SMSLogListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for listing SMS logs
    """
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = SMSLog
        fields = [
            'id', 'recipient_phone', 'message', 'status', 'status_display',
            'sent_at', 'created_at'
        ]


class SendSMSSerializer(serializers.Serializer):
    """Serializer for sending one SMS"""
    recipient_phone = serializers.CharField(max_length=20)
    message = serializers.CharField(max_length=1000)
    template_used = serializers.CharField(max_length=100, required=False, allow_blank=True)


class BulkSMSSerializer(serializers.Serializer):
    """
    Serializer for sending bulk SMS
    """
    phone_numbers = serializers.ListField(
        child=serializers.CharField(max_length=20),
        help_text="List of recipient phone numbers"
    )
    message = serializers.CharField(
        max_length=1000,
        help_text="SMS message content"
    )
    template_used = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        help_text="Optional template identifier"
    )


# ==============================================================================
# EMAIL LOG SERIALIZERS
# ==============================================================================

class EmailLogSerializer(serializers.ModelSerializer):
    """
    Full serializer for Email logs
    """
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = EmailLog
        fields = [
            'id', 'recipient_email', 'subject', 'body',
            'status', 'status_display',
            'sent_at', 'opened_at', 'clicked_at',
            'provider_response', 'template_used',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'status', 'sent_at', 'opened_at', 'clicked_at',
            'created_at', 'updated_at'
        ]


class EmailLogListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for listing Email logs
    """
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = EmailLog
        fields = [
            'id', 'recipient_email', 'subject', 'body',
            'status', 'status_display',
            'sent_at', 'opened_at', 'created_at'
        ]


class SendEmailSerializer(serializers.Serializer):
    """Serializer for sending one email"""
    recipient_email = serializers.EmailField()
    subject = serializers.CharField(max_length=255)
    body = serializers.CharField()
    template_used = serializers.CharField(max_length=100, required=False, allow_blank=True)


class BulkEmailSerializer(serializers.Serializer):
    """
    Serializer for sending bulk emails
    """
    email_addresses = serializers.ListField(
        child=serializers.EmailField(),
        help_text="List of recipient email addresses"
    )
    subject = serializers.CharField(
        max_length=255,
        help_text="Email subject"
    )
    body = serializers.CharField(
        help_text="Email body (HTML or plain text)"
    )
    template_used = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        help_text="Optional template identifier"
    )


# ==============================================================================
# PTM SERIALIZERS
# ==============================================================================

class PTMEventSerializer(serializers.ModelSerializer):
    """
    Full serializer for PTM Event
    """
    created_by_name = serializers.SerializerMethodField()
    total_slots = serializers.SerializerMethodField()
    available_slots = serializers.SerializerMethodField()
    booked_slots = serializers.SerializerMethodField()

    class Meta:
        model = PTMEvent
        fields = [
            'id', 'name', 'description',
            'date', 'start_time', 'end_time',
            'slot_duration_minutes',
            'is_virtual', 'meeting_link',
            'is_active',
            'total_slots', 'available_slots', 'booked_slots',
            'created_by', 'created_by_name',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_by', 'created_at', 'updated_at']

    def get_created_by_name(self, obj):
        """Get creator's full name"""
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None

    def get_total_slots(self, obj):
        """Get total number of slots for this event"""
        return obj.slots.count()

    def get_available_slots(self, obj):
        """Get number of available slots"""
        return obj.slots.filter(is_available=True).count()

    def get_booked_slots(self, obj):
        """Get number of booked slots"""
        return PTMBooking.objects.filter(
            slot__event=obj,
            status='booked'
        ).count()


class PTMEventListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for listing PTM events
    """
    created_by_name = serializers.SerializerMethodField()
    total_slots = serializers.SerializerMethodField()
    available_slots = serializers.SerializerMethodField()

    class Meta:
        model = PTMEvent
        fields = [
            'id', 'name', 'date', 'start_time', 'end_time',
            'is_virtual', 'is_active',
            'total_slots', 'available_slots',
            'created_by_name', 'created_at'
        ]

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None

    def get_total_slots(self, obj):
        return obj.slots.count()

    def get_available_slots(self, obj):
        return obj.slots.filter(is_available=True).count()


class PTMSlotSerializer(serializers.ModelSerializer):
    """
    Full serializer for PTM Slot
    """
    teacher_name = serializers.SerializerMethodField()
    event_name = serializers.CharField(source='event.name', read_only=True)
    event_date = serializers.DateField(source='event.date', read_only=True)
    is_booked = serializers.SerializerMethodField()
    booking_count = serializers.SerializerMethodField()

    class Meta:
        model = PTMSlot
        fields = [
            'id', 'event', 'event_name', 'event_date',
            'teacher', 'teacher_name',
            'start_time', 'end_time',
            'is_available', 'is_booked', 'booking_count',
            'meeting_link',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate(self, attrs):
        request = _request(self)
        start = attrs.get('start_time', getattr(self.instance, 'start_time', None))
        end = attrs.get('end_time', getattr(self.instance, 'end_time', None))
        if start and end and end <= start:
            raise serializers.ValidationError({'end_time': 'End time must be after start time.'})
        if request is not None:
            ensure_same_organization(request, attrs.get('event'))
            teacher = attrs.get('teacher')
            if teacher is not None:
                if not _user_in_school(request, teacher):
                    raise serializers.ValidationError({'teacher': 'Teacher is not in your school.'})
                if get_role(request.user) == 'school_staff' and teacher.id != request.user.id:
                    raise serializers.ValidationError({'teacher': 'You can only create slots for yourself.'})
        return attrs

    def get_teacher_name(self, obj):
        """Get teacher's full name"""
        return obj.teacher.get_full_name() or obj.teacher.username

    def get_is_booked(self, obj):
        """Check if slot has any active bookings"""
        return PTMBooking.objects.filter(
            slot=obj,
            status='booked'
        ).exists()

    def get_booking_count(self, obj):
        """Get count of bookings for this slot"""
        return obj.bookings.filter(status='booked').count()


class PTMSlotListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for listing PTM slots
    """
    teacher_name = serializers.SerializerMethodField()
    event_name = serializers.CharField(source='event.name', read_only=True)
    is_booked = serializers.SerializerMethodField()

    class Meta:
        model = PTMSlot
        fields = [
            'id', 'event', 'event_name',
            'teacher', 'teacher_name',
            'start_time', 'end_time',
            'is_available', 'is_booked'
        ]

    def get_teacher_name(self, obj):
        return obj.teacher.get_full_name() or obj.teacher.username

    def get_is_booked(self, obj):
        return PTMBooking.objects.filter(
            slot=obj,
            status='booked'
        ).exists()


class PTMBookingSerializer(serializers.ModelSerializer):
    """
    Full serializer for PTM Booking
    """
    parent_name = serializers.SerializerMethodField()
    student_name = serializers.SerializerMethodField()
    teacher_name = serializers.SerializerMethodField()
    event_name = serializers.CharField(source='slot.event.name', read_only=True)
    event_date = serializers.DateField(source='slot.event.date', read_only=True)
    slot_start_time = serializers.TimeField(source='slot.start_time', read_only=True)
    slot_end_time = serializers.TimeField(source='slot.end_time', read_only=True)
    meeting_link = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = PTMBooking
        fields = [
            'id', 'slot', 'event_name', 'event_date',
            'slot_start_time', 'slot_end_time',
            'parent', 'parent_name',
            'student', 'student_name',
            'teacher_name',
            'status', 'status_display',
            'notes', 'teacher_notes',
            'parent_attended', 'attendance_marked_at', 'attendance_marked_by',
            'reminder_sent', 'reminder_sent_at',
            'meeting_link',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'parent', 'status', 'parent_attended', 'attendance_marked_at', 'attendance_marked_by',
            'reminder_sent', 'reminder_sent_at',
            'created_at', 'updated_at'
        ]
        validators = []  # uniqueness of (slot, student) is handled in validate()/create()

    def create(self, validated_data):
        # Re-booking a slot the student previously cancelled re-uses that row
        previous = PTMBooking.objects.filter(
            slot=validated_data['slot'], student=validated_data['student']
        ).exclude(status='booked').first()
        if previous is not None:
            for key, value in validated_data.items():
                setattr(previous, key, value)
            previous.status = 'booked'
            previous.parent_attended = False
            previous.attendance_marked_at = None
            previous.attendance_marked_by = None
            previous.save()
            return previous
        return super().create(validated_data)

    def validate(self, attrs):
        request = _request(self)
        if request is None:
            return attrs
        role = get_role(request.user)
        slot = attrs.get('slot')
        student = attrs.get('student')

        if self.instance is not None:
            if (slot is not None and slot.pk != self.instance.slot_id) or \
               (student is not None and student.pk != self.instance.student_id):
                raise serializers.ValidationError('Slot and student cannot be changed; cancel and rebook instead.')
            if role not in ('school_admin', 'super_admin', 'school_staff'):
                attrs.pop('teacher_notes', None)
            return attrs

        if role not in ('parent', 'school_admin', 'super_admin'):
            raise serializers.ValidationError('Only parents (or school administrators) can book a slot.')
        ensure_same_organization(request, slot, attr='event.organization_id')
        ensure_same_organization(request, student)
        if role == 'parent' and student.pk not in parent_student_ids(request.user):
            raise serializers.ValidationError({'student': 'You can only book for your own children.'})
        attrs.pop('teacher_notes', None) if role == 'parent' else None

        if not slot.event.is_active:
            raise serializers.ValidationError({'slot': 'This PTM event is not accepting bookings.'})
        if not slot.is_available or PTMBooking.objects.filter(slot=slot, status='booked').exists():
            raise serializers.ValidationError({'slot': 'This slot is not available for booking.'})
        return attrs

    def get_parent_name(self, obj):
        """Get parent's full name"""
        return obj.parent.get_full_name() or obj.parent.username

    def get_student_name(self, obj):
        """Get student's full name"""
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_teacher_name(self, obj):
        """Get teacher's full name"""
        return obj.slot.teacher.get_full_name() or obj.slot.teacher.username

    def get_meeting_link(self, obj):
        """Get meeting link (slot-specific or event default)"""
        if obj.slot.meeting_link:
            return obj.slot.meeting_link
        return obj.slot.event.meeting_link if obj.slot.event.is_virtual else None


class PTMBookingListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for listing PTM bookings
    """
    parent_name = serializers.SerializerMethodField()
    student_name = serializers.SerializerMethodField()
    teacher_name = serializers.SerializerMethodField()
    event_name = serializers.CharField(source='slot.event.name', read_only=True)
    event_date = serializers.DateField(source='slot.event.date', read_only=True)
    slot_time = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = PTMBooking
        fields = [
            'id', 'event_name', 'event_date', 'slot_time',
            'parent_name', 'student_name', 'teacher_name',
            'status', 'status_display',
            'parent_attended', 'created_at'
        ]

    def get_parent_name(self, obj):
        return obj.parent.get_full_name() or obj.parent.username

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_teacher_name(self, obj):
        return obj.slot.teacher.get_full_name() or obj.slot.teacher.username

    def get_slot_time(self, obj):
        """Get formatted slot time"""
        return f"{obj.slot.start_time.strftime('%H:%M')}-{obj.slot.end_time.strftime('%H:%M')}"


class BulkSlotCreateSerializer(serializers.Serializer):
    """
    Serializer for bulk creating teacher availability slots
    """
    event = serializers.UUIDField(
        help_text="PTM Event ID"
    )
    teacher = serializers.IntegerField(
        help_text="Teacher user ID"
    )
    start_time = serializers.TimeField(
        help_text="Start time for slots"
    )
    end_time = serializers.TimeField(
        help_text="End time for slots"
    )
    slot_duration = serializers.IntegerField(
        required=False,
        min_value=1,
        max_value=480,
        help_text="Slot duration in minutes (defaults to event's slot_duration)"
    )
    meeting_link = serializers.URLField(
        required=False,
        allow_blank=True,
        help_text="Meeting link for all created slots"
    )

    def validate(self, attrs):
        if attrs['end_time'] <= attrs['start_time']:
            raise serializers.ValidationError({'end_time': 'End time must be after start time.'})
        return attrs
