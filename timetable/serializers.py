"""
Serializers for Timetable App
"""

from django.db import transaction
from rest_framework import serializers
from tenants.mixins import ensure_same_organization
from .models import Period, TimetableTemplate, TimetableEntry, SubstitutionEntry


class PeriodSerializer(serializers.ModelSerializer):
    """Serializer for Period model."""
    duration_minutes = serializers.ReadOnlyField()

    class Meta:
        model = Period
        fields = [
            'id', 'name', 'start_time', 'end_time', 'period_type',
            'display_order', 'is_active', 'duration_minutes',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'duration_minutes']

    def validate(self, data):
        start = data.get('start_time', getattr(self.instance, 'start_time', None))
        end = data.get('end_time', getattr(self.instance, 'end_time', None))
        if start and end and start >= end:
            raise serializers.ValidationError({'end_time': 'End time must be after the start time.'})
        return data


class TimetableTemplateSerializer(serializers.ModelSerializer):
    """Serializer for TimetableTemplate model with nested periods."""
    periods_detail = PeriodSerializer(source='periods', many=True, read_only=True)
    period_count = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)

    class Meta:
        model = TimetableTemplate
        fields = [
            'id', 'name', 'academic_year', 'academic_year_name',
            'periods', 'periods_detail', 'period_count',
            'is_default', 'is_active',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_period_count(self, obj):
        """Get count of periods in this template."""
        return obj.periods.count()

    def validate(self, data):
        request = self.context.get('request')
        ensure_same_organization(request, data.get('academic_year'))
        for period in data.get('periods') or []:
            ensure_same_organization(request, period)
        return data


class TimetableEntrySerializer(serializers.ModelSerializer):
    """Serializer for TimetableEntry model with detailed information."""
    section_name = serializers.CharField(source='section.full_name', read_only=True)
    subject_name = serializers.CharField(source='subject.name', read_only=True)
    teacher_name = serializers.SerializerMethodField()
    period_name = serializers.CharField(source='period.name', read_only=True)
    period_start_time = serializers.TimeField(source='period.start_time', read_only=True)
    period_end_time = serializers.TimeField(source='period.end_time', read_only=True)
    period_type = serializers.CharField(source='period.period_type', read_only=True)
    day_name = serializers.CharField(source='get_day_of_week_display', read_only=True)

    class Meta:
        model = TimetableEntry
        fields = [
            'id', 'template', 'section', 'section_name',
            'subject', 'subject_name', 'teacher', 'teacher_name',
            'period', 'period_name', 'period_start_time', 'period_end_time', 'period_type',
            'day_of_week', 'day_name', 'room', 'is_active',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_teacher_name(self, obj):
        """Get teacher's full name."""
        if obj.teacher:
            return obj.teacher.full_name
        return None

    def validate(self, data):
        request = self.context.get('request')
        ensure_same_organization(request, data.get('template'), data.get('period'),
                                 data.get('subject'))
        ensure_same_organization(request, data.get('template'), attr='academic_year.organization_id')
        ensure_same_organization(request, data.get('section'), attr='academic_year.organization_id')
        ensure_same_organization(request, data.get('teacher'), attr='user.organization_id')
        return data


class SubstitutionEntrySerializer(serializers.ModelSerializer):
    """Serializer for SubstitutionEntry model."""
    original_teacher_name = serializers.SerializerMethodField()
    substitute_teacher_name = serializers.CharField(source='substitute_teacher.full_name', read_only=True)
    section_name = serializers.CharField(source='original_entry.section.full_name', read_only=True)
    subject_name = serializers.CharField(source='original_entry.subject.name', read_only=True)
    period_name = serializers.CharField(source='original_entry.period.name', read_only=True)
    day_of_week = serializers.IntegerField(source='original_entry.day_of_week', read_only=True)
    day_name = serializers.CharField(source='original_entry.get_day_of_week_display', read_only=True)
    created_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()

    class Meta:
        model = SubstitutionEntry
        fields = [
            'id', 'original_entry', 'original_teacher_name',
            'substitute_teacher', 'substitute_teacher_name',
            'section_name', 'subject_name', 'period_name',
            'day_of_week', 'day_name', 'date', 'reason', 'status',
            'created_by', 'created_by_name',
            'approved_by', 'approved_by_name', 'approved_at',
            'notes', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'approved_by', 'approved_at']

    def get_original_teacher_name(self, obj):
        """Get original teacher's full name."""
        if obj.original_entry.teacher:
            return obj.original_entry.teacher.full_name
        return None

    def get_created_by_name(self, obj):
        """Get created by user's name."""
        if obj.created_by:
            return f"{obj.created_by.user.first_name} {obj.created_by.user.last_name}"
        return None

    def get_approved_by_name(self, obj):
        """Get approved by user's name."""
        if obj.approved_by:
            return f"{obj.approved_by.user.first_name} {obj.approved_by.user.last_name}"
        return None


class WeeklyTimetableSerializer(serializers.Serializer):
    """
    Serializer for formatting weekly timetable view.
    Groups timetable entries by day for easy display.
    """
    day = serializers.IntegerField()
    day_name = serializers.CharField()
    entries = TimetableEntrySerializer(many=True)


class TeacherScheduleSerializer(serializers.Serializer):
    """
    Serializer for teacher's weekly schedule.
    Shows all periods assigned to a specific teacher.
    """
    teacher_id = serializers.UUIDField()
    teacher_name = serializers.CharField()
    schedule = serializers.ListField(child=serializers.DictField())
    total_periods = serializers.IntegerField()


class SectionWeeklyTimetableSerializer(serializers.Serializer):
    """
    Serializer for section's complete weekly timetable.
    Organized by day and period for UI display.
    """
    section_id = serializers.UUIDField()
    section_name = serializers.CharField()
    academic_year = serializers.CharField()
    template_name = serializers.CharField()
    days = serializers.ListField(child=serializers.DictField())
    periods = PeriodSerializer(many=True)


class BulkTimetableEntrySerializer(serializers.Serializer):
    """
    Serializer for bulk creation of timetable entries.
    Accepts a list of entries to create at once.
    """
    entries = TimetableEntrySerializer(many=True)

    def create(self, validated_data):
        """Create multiple timetable entries at once."""
        entries_data = validated_data.get('entries', [])
        created_entries = []

        # All or nothing: a conflict on any row rolls the whole batch back
        with transaction.atomic():
            for entry_data in entries_data:
                entry = TimetableEntry.objects.create(**entry_data)
                created_entries.append(entry)

        return {'entries': created_entries}
