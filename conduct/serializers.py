"""Validation and role-aware shaping for the behaviour log."""
from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework import serializers

from academics.models import Student

from .access import STAFF_WRITABLE_TYPES, is_counsellor_or_admin
from .models import ENTRY_TYPES, SEVERITIES, BehaviourEntry


class _Clean(serializers.CharField):
    def to_internal_value(self, data):
        cleaned = strip_tags(super().to_internal_value(data)).strip()
        if not cleaned and not self.allow_blank:
            self.fail('blank')  # markup-only text ("<b></b>") is blank once sanitised
        return cleaned


class BehaviourEntrySerializer(serializers.ModelSerializer):
    student = serializers.PrimaryKeyRelatedField(queryset=Student.objects.all())
    title = _Clean(max_length=150)
    description = _Clean(required=False, allow_blank=True, max_length=4000)
    follow_up = _Clean(required=False, allow_blank=True, max_length=2000)
    private_notes = _Clean(required=False, allow_blank=True, max_length=4000)
    severity = serializers.ChoiceField(choices=SEVERITIES, required=False, allow_blank=True)
    occurred_on = serializers.DateField(required=False)
    student_name = serializers.SerializerMethodField()
    author_name = serializers.SerializerMethodField()
    entry_type_display = serializers.CharField(source='get_entry_type_display', read_only=True)
    can_edit = serializers.SerializerMethodField()

    class Meta:
        model = BehaviourEntry
        fields = (
            'id', 'student', 'student_name', 'entry_type', 'entry_type_display', 'severity',
            'occurred_on', 'title', 'description', 'follow_up', 'follow_up_date',
            'follow_up_done', 'visible_to_parents', 'private_notes', 'author_name',
            'can_edit', 'created_at', 'updated_at',
        )
        read_only_fields = ('id', 'created_at', 'updated_at')

    def _user(self):
        return self.context['request'].user

    def get_student_name(self, obj):
        return f'{obj.student.first_name} {obj.student.last_name}'.strip()

    def get_author_name(self, obj):
        a = obj.author
        return (a.get_full_name() or a.username) if a else ''

    def get_can_edit(self, obj):
        user = self._user()
        return is_counsellor_or_admin(user) or obj.author_id == user.id

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not is_counsellor_or_admin(self._user()):
            data.pop('private_notes', None)  # field-level permission
        return data

    def validate_student(self, student):
        org = getattr(self.context['request'], 'organization', None)
        if org is None or student.organization_id != org.id:
            raise serializers.ValidationError('Student not found.')
        return student

    def validate(self, attrs):
        user = self._user()
        privileged = is_counsellor_or_admin(user)
        if not privileged:
            if attrs.get('private_notes'):
                raise serializers.ValidationError(
                    {'private_notes': 'Only counsellors and administrators can write private notes.'})
            # An empty value from someone who may not write notes is ignored, never saved: it
            # would wipe the notes a counsellor added.
            attrs.pop('private_notes', None)
            etype = attrs.get('entry_type') or (self.instance.entry_type if self.instance else None)
            if etype not in STAFF_WRITABLE_TYPES:
                raise serializers.ValidationError(
                    {'entry_type': 'Only counsellors and administrators can record this type of entry.'})
        if self.instance is not None and 'student' in attrs and attrs['student'].pk != self.instance.student_id:
            raise serializers.ValidationError({'student': 'An entry cannot be moved to another student.'})
        occurred = attrs.get('occurred_on')
        if occurred and occurred > timezone.localdate():
            raise serializers.ValidationError({'occurred_on': 'Cannot be in the future.'})
        if self.instance is None:
            attrs.setdefault('occurred_on', timezone.localdate())
        etype = attrs.get('entry_type') or (self.instance.entry_type if self.instance else '')
        if etype == 'achievement':
            attrs['severity'] = ''
        return attrs


class ParentBehaviourSerializer(serializers.ModelSerializer):
    """What a parent sees of a shared entry: no private notes, no author,
    no internal flags."""
    entry_type_display = serializers.CharField(source='get_entry_type_display', read_only=True)

    class Meta:
        model = BehaviourEntry
        fields = ('id', 'entry_type', 'entry_type_display', 'severity', 'occurred_on',
                  'title', 'description', 'follow_up', 'follow_up_date', 'follow_up_done')
        read_only_fields = fields
