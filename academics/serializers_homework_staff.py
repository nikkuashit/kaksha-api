"""Serializers for the staff homework endpoints (academics/views_homework_staff.py)."""
from decimal import Decimal

from django.utils import timezone
from rest_framework import serializers

from .models import Homework, Section, Subject

# Same allow-list and size limit as announcement attachments.
from communications.attachments import ATTACHMENT_EXTENSIONS, max_file_mb
from visitors.validators import validate_upload
from kaksha.serializer_fields import SignedFileField


def _file_url(request, f):
    if not f:
        return None
    from kaksha.private_files import sign_file_url
    return sign_file_url(request, f)


def homework_status(hw, today=None):
    today = today or timezone.localdate()
    return 'open' if hw.is_active and hw.due_date >= today else 'closed'


class HomeworkSerializer(serializers.ModelSerializer):
    """Read shape. Counts come from queryset annotations when present."""
    subject = serializers.SerializerMethodField()
    section = serializers.SerializerMethodField()
    teacher_name = serializers.SerializerMethodField()
    attachment_url = serializers.SerializerMethodField()
    attachment_name = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    submitted_count = serializers.SerializerMethodField()
    total_students = serializers.SerializerMethodField()
    graded_count = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()

    class Meta:
        model = Homework
        fields = [
            'id', 'title', 'description', 'subject', 'section', 'teacher_name',
            'assigned_date', 'due_date', 'priority', 'attachment_url', 'attachment_name',
            'is_active', 'status', 'submitted_count', 'total_students', 'graded_count',
            'can_edit', 'created_at',
        ]

    def get_subject(self, obj):
        return {'id': str(obj.subject_id), 'name': obj.subject.name, 'code': obj.subject.code}

    def get_section(self, obj):
        return {'id': str(obj.section_id), 'name': obj.section.full_name}

    def get_teacher_name(self, obj):
        t = obj.teacher
        if not t:
            return ''
        return t.user.get_full_name() or t.user.username

    def get_attachment_url(self, obj):
        return _file_url(self.context.get('request'), obj.attachment)

    def get_attachment_name(self, obj):
        return obj.attachment.name.rsplit('/', 1)[-1] if obj.attachment else ''

    def get_status(self, obj):
        return homework_status(obj)

    def get_submitted_count(self, obj):
        return getattr(obj, 'submitted_count', 0)

    def get_total_students(self, obj):
        return getattr(obj, 'total_students', 0)

    def get_graded_count(self, obj):
        return getattr(obj, 'graded_count', 0)

    def get_can_edit(self, obj):
        profile = getattr(self.context['request'].user, 'profile', None)
        return bool(self.context.get('is_admin') or (profile and obj.teacher_id == profile.pk))


class HomeworkWriteSerializer(serializers.ModelSerializer):
    """Create (section + subject required) and PATCH (section/subject are fixed)."""
    section = serializers.PrimaryKeyRelatedField(queryset=Section.objects.none())
    subject = serializers.PrimaryKeyRelatedField(queryset=Subject.objects.none())
    attachment = SignedFileField(required=False, allow_null=True)
    remove_attachment = serializers.BooleanField(required=False, write_only=True, default=False)
    assigned_date = serializers.DateField(required=False)

    class Meta:
        model = Homework
        fields = ['title', 'description', 'subject', 'section', 'assigned_date', 'due_date',
                  'priority', 'attachment', 'remove_attachment']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        org = self.context.get('organization')
        if org is not None:
            self.fields['section'].queryset = Section.objects.filter(academic_year__organization=org)
            self.fields['subject'].queryset = Subject.all_objects.filter(organization=org, is_active=True)
        if self.instance is not None:
            # section and subject cannot move once homework exists
            self.fields.pop('section')
            self.fields.pop('subject')

    def validate_title(self, v):
        v = v.strip()
        if not v:
            raise serializers.ValidationError('Title is required.')
        return v

    def validate_attachment(self, f):
        if f is None:
            return f
        return validate_upload(f, ATTACHMENT_EXTENSIONS, max_file_mb())

    def validate(self, attrs):
        assigned = attrs.get('assigned_date') or (self.instance.assigned_date if self.instance else timezone.localdate())
        due = attrs.get('due_date') or (self.instance.due_date if self.instance else None)
        if due and due < assigned:
            raise serializers.ValidationError({'due_date': 'Due date cannot be before the assigned date.'})
        return attrs


class GradeSerializer(serializers.Serializer):
    marks_obtained = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=Decimal('0'))
    max_marks = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=Decimal('0.01'), required=False)
    teacher_feedback = serializers.CharField(required=False, allow_blank=True, max_length=2000, default='')

    def validate(self, attrs):
        sub = self.context['submission']
        max_marks = attrs.get('max_marks') or sub.max_marks
        if max_marks is None:
            raise serializers.ValidationError({'max_marks': 'Maximum marks are required for the first grade.'})
        if attrs['marks_obtained'] > max_marks:
            raise serializers.ValidationError({'marks_obtained': 'Marks cannot exceed the maximum marks.'})
        attrs['max_marks'] = max_marks
        return attrs
