from rest_framework import serializers

from .models import AttendanceSettings


class AttendanceModeSettingsSerializer(serializers.ModelSerializer):
    """Contract: GET/PATCH /academics/attendance-settings/current/"""
    low_attendance_threshold = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=0, max_value=100, coerce_to_string=False, required=False)
    daily_present_threshold_percent = serializers.IntegerField(min_value=1, max_value=100, required=False)
    max_backdated_days = serializers.IntegerField(min_value=0, required=False)

    class Meta:
        model = AttendanceSettings
        fields = ['mode', 'daily_present_threshold_percent', 'allow_backdated_entry', 'max_backdated_days',
                  'notify_parents_on_absent', 'low_attendance_threshold', 'mode_changed_at']
        read_only_fields = ['mode_changed_at']
