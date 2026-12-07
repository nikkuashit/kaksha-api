"""Serializers for guardian-safety flags and student alerts."""
from django.utils import timezone
from rest_framework import serializers

from .models import StudentParent
from .models_safety import StudentAlert, restriction_is_active


class GuardianLinkSerializer(serializers.ModelSerializer):
    """One guardian of one student, with the safety flags. `id` is the link, `guardian_id` the Parent."""
    guardian_id = serializers.UUIDField(source='parent_id', read_only=True)
    name = serializers.SerializerMethodField()
    relation = serializers.CharField(source='parent.relation', read_only=True)
    phone = serializers.CharField(source='parent.phone', read_only=True)
    alternate_phone = serializers.CharField(source='parent.alternate_phone', read_only=True)
    email = serializers.CharField(source='parent.email', read_only=True)
    is_ended = serializers.SerializerMethodField()
    restriction_active = serializers.SerializerMethodField()

    class Meta:
        model = StudentParent
        fields = [
            'id', 'guardian_id', 'name', 'relation', 'phone', 'alternate_phone', 'email',
            'is_primary', 'can_pickup', 'is_emergency_contact', 'has_custody', 'lives_with',
            'portal_access', 'priority', 'end_date', 'is_ended',
            'restriction_note', 'restriction_expires_on', 'restriction_active',
        ]
        read_only_fields = fields

    def get_name(self, obj):
        return f'{obj.parent.first_name} {obj.parent.last_name}'.strip()

    def get_is_ended(self, obj):
        return bool(obj.end_date and obj.end_date <= timezone.localdate())

    def get_restriction_active(self, obj):
        return restriction_is_active(obj)


class GuardianFlagsSerializer(serializers.Serializer):
    """Writable flags (PATCH). Dates and restrictions have their own endpoints."""
    is_primary = serializers.BooleanField(required=False)
    can_pickup = serializers.BooleanField(required=False)
    is_emergency_contact = serializers.BooleanField(required=False)
    has_custody = serializers.BooleanField(required=False)
    lives_with = serializers.BooleanField(required=False)
    portal_access = serializers.BooleanField(required=False)
    priority = serializers.IntegerField(required=False, min_value=0, max_value=1000)


class GuardianEndSerializer(serializers.Serializer):
    end_date = serializers.DateField(required=False)


class GuardianRestrictionSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=2000)
    expires_on = serializers.DateField(required=False, allow_null=True)

    def validate_note(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('A restriction note is required.')
        return value

    def validate_expires_on(self, value):
        if value is not None and value < timezone.localdate():
            raise serializers.ValidationError('The expiry date cannot be in the past.')
        return value


class ReorderSerializer(serializers.Serializer):
    guardian_ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)


class StudentAlertSerializer(serializers.ModelSerializer):
    class Meta:
        model = StudentAlert
        fields = ['id', 'student', 'type', 'severity', 'title', 'detail', 'active',
                  'starts_on', 'ends_on', 'created_by', 'created_at']
        read_only_fields = ['id', 'student', 'type', 'created_by', 'created_at']

    def validate(self, attrs):
        starts = attrs.get('starts_on', getattr(self.instance, 'starts_on', None))
        ends = attrs.get('ends_on', getattr(self.instance, 'ends_on', None))
        if starts and ends and ends < starts:
            raise serializers.ValidationError({'ends_on': 'ends_on cannot be before starts_on.'})
        return attrs
