import os
import re

from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework import serializers

from kaksha.image_upload import sniff_format
from kaksha.private_files import sign_file_url

from . import services
from .models import StudentLeaveRequest

_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_IMAGE_FORMATS = {'.jpg': 'JPEG', '.jpeg': 'JPEG', '.png': 'PNG', '.webp': 'WEBP'}


def clean_text(value, max_length, field):
    """Plain text only: tags and control characters removed, whitespace trimmed."""
    cleaned = _CONTROL.sub('', strip_tags(value or '')).strip()
    if len(cleaned) > max_length:
        raise serializers.ValidationError({field: f'At most {max_length} characters.'})
    return cleaned


def validate_attachment(f):
    """Medical note: PDF/JPEG/PNG/WebP up to 5 MB; the content must match the extension."""
    ext = os.path.splitext(getattr(f, 'name', '') or '')[1].lower()
    if ext not in services.ATTACHMENT_EXTENSIONS:
        raise serializers.ValidationError(
            f"File type '{ext or 'unknown'}' is not allowed. Allowed: {', '.join(services.ATTACHMENT_EXTENSIONS)}.")
    if (getattr(f, 'size', 0) or 0) > services.MAX_ATTACHMENT_MB * 1024 * 1024:
        raise serializers.ValidationError(f'File too large. Maximum size is {services.MAX_ATTACHMENT_MB} MB.')
    head = f.read(16)
    f.seek(0)
    ok = head.startswith(b'%PDF-') if ext == '.pdf' else sniff_format(head) == _IMAGE_FORMATS[ext]
    if not ok:
        raise serializers.ValidationError('The file content does not match its type.')
    return f


def _user_name(user):
    if user is None:
        return ''
    return user.get_full_name().strip() or user.get_username()


class StudentLeaveRequestSerializer(serializers.ModelSerializer):
    """Read representation. Expects select_related student__current_section__grade, requested_by, decided_by."""
    student_name = serializers.CharField(source='student.full_name', read_only=True)
    admission_number = serializers.CharField(source='student.admission_number', read_only=True)
    section_id = serializers.UUIDField(source='student.current_section_id', read_only=True)
    section_name = serializers.SerializerMethodField()
    days = serializers.SerializerMethodField()
    attachment_url = serializers.SerializerMethodField()
    attachment_name = serializers.SerializerMethodField()
    requested_by_name = serializers.SerializerMethodField()
    decided_by_name = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = StudentLeaveRequest
        fields = [
            'id', 'student', 'student_name', 'admission_number', 'section_id', 'section_name',
            'from_date', 'to_date', 'days', 'reason_type', 'reason', 'half_day', 'session',
            'attachment_url', 'attachment_name', 'status', 'requested_by_name', 'decided_by_name',
            'decided_at', 'decision_note', 'can_cancel', 'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_section_name(self, obj):
        section = obj.student.current_section
        return section.full_name if section else ''

    def get_days(self, obj):
        return (obj.to_date - obj.from_date).days + 1

    def get_attachment_url(self, obj):
        return sign_file_url(self.context.get('request'), obj.attachment) if obj.attachment else None

    def get_attachment_name(self, obj):
        return obj.attachment.name.rsplit('/', 1)[-1] if obj.attachment else ''

    def get_requested_by_name(self, obj):
        return _user_name(obj.requested_by)

    def get_decided_by_name(self, obj):
        return _user_name(obj.decided_by)

    def get_can_cancel(self, obj):
        if not self.context.get('is_parent'):
            return False
        return can_cancel(obj, timezone.localdate())


def can_cancel(req, today):
    """Pending any time; approved only while the leave has not started."""
    if req.status == StudentLeaveRequest.PENDING:
        return True
    return req.status == StudentLeaveRequest.APPROVED and req.from_date > today


class StudentLeaveCreateSerializer(serializers.Serializer):
    from_date = serializers.DateField()
    to_date = serializers.DateField(required=False)
    reason_type = serializers.ChoiceField(choices=StudentLeaveRequest.REASON_CHOICES)
    reason = serializers.CharField(required=False, allow_blank=True, trim_whitespace=True)
    half_day = serializers.BooleanField(required=False, default=False)
    session = serializers.ChoiceField(choices=StudentLeaveRequest.SESSION_CHOICES, required=False, allow_blank=True)
    attachment = serializers.FileField(required=False, allow_null=True)

    def validate_attachment(self, f):
        return validate_attachment(f) if f else None

    def validate_reason(self, value):
        return clean_text(value, 500, 'reason') if value else ''

    def validate(self, data):
        today = timezone.localdate()
        start = data['from_date']
        end = data.get('to_date') or start
        data['to_date'] = end
        earliest, latest = services.date_window(today)
        if end < start:
            raise serializers.ValidationError({'to_date': 'The end date cannot be before the start date.'})
        if start < earliest:
            raise serializers.ValidationError(
                {'from_date': f'Leave can start at most {services.MAX_PAST_DAYS} days in the past.'})
        if start > latest:
            raise serializers.ValidationError({'from_date': 'That date is too far in the future.'})
        if (end - start).days + 1 > services.MAX_SPAN_DAYS:
            raise serializers.ValidationError(
                {'to_date': f'A leave request can cover at most {services.MAX_SPAN_DAYS} days.'})
        if data.get('half_day'):
            if start != end:
                raise serializers.ValidationError({'half_day': 'A half day is only possible for a single date.'})
            if not data.get('session'):
                raise serializers.ValidationError({'session': 'Choose morning or afternoon for a half day.'})
        else:
            data['session'] = ''
        if data['reason_type'] == 'other' and not data.get('reason'):
            raise serializers.ValidationError({'reason': 'Please tell the school the reason.'})
        data.setdefault('reason', '')
        return data
