from rest_framework import serializers

from kaksha.private_files import sign_file_url

from .models import AbsenceReportSettings, ReportJob, SavedList, SystemBanner


class AbsenceSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = AbsenceReportSettings
        fields = ['chronic_percent', 'chronic_days', 'min_marked_days', 'lookback_days']
        extra_kwargs = {'lookback_days': {'min_value': 1}}


class SavedListSerializer(serializers.ModelSerializer):
    owner_name = serializers.SerializerMethodField()
    is_owner = serializers.SerializerMethodField()

    class Meta:
        model = SavedList
        fields = ['id', 'name', 'entity', 'columns', 'filters', 'is_shared', 'owner_name', 'is_owner',
                  'created_at', 'updated_at']
        read_only_fields = ['id', 'owner_name', 'is_owner', 'created_at', 'updated_at']

    def get_owner_name(self, obj):
        return obj.owner.get_full_name() or obj.owner.username

    def get_is_owner(self, obj):
        req = self.context.get('request')
        return bool(req and obj.owner_id == req.user.id)


class ReportJobSerializer(serializers.ModelSerializer):
    download_url = serializers.SerializerMethodField()
    expired = serializers.SerializerMethodField()
    watermark_text = serializers.SerializerMethodField()

    class Meta:
        model = ReportJob
        fields = ['id', 'kind', 'title', 'file_format', 'status', 'attempts', 'error', 'row_count',
                  'created_at', 'started_at', 'finished_at', 'expires_at', 'expired', 'download_url',
                  'watermark_text']

    def get_expired(self, obj):
        return obj.is_expired

    def get_watermark_text(self, obj):
        return (obj.watermark or {}).get('text', '')

    def get_download_url(self, obj):
        if obj.status != ReportJob.DONE or not obj.file or obj.is_expired:
            return None
        return sign_file_url(self.context.get('request'), obj.file)


class SystemBannerSerializer(serializers.ModelSerializer):
    scope = serializers.SerializerMethodField()

    class Meta:
        model = SystemBanner
        fields = ['id', 'message', 'level', 'starts_at', 'ends_at', 'audience_roles', 'is_active', 'scope',
                  'created_at']
        read_only_fields = ['id', 'scope', 'created_at']

    def get_scope(self, obj):
        return 'platform' if obj.organization_id is None else 'school'

    def validate_audience_roles(self, value):
        from accounts.models import UserProfile
        from accounts.permissions import DRIVER
        valid = {code for code, _ in UserProfile.ROLE_CHOICES} | {DRIVER}
        if not isinstance(value, list) or any(v not in valid for v in value):
            raise serializers.ValidationError('Unknown role in audience.')
        return sorted(set(value))

    def validate(self, attrs):
        s = attrs.get('starts_at', getattr(self.instance, 'starts_at', None))
        e = attrs.get('ends_at', getattr(self.instance, 'ends_at', None))
        if s and e and e <= s:
            raise serializers.ValidationError({'ends_at': 'Must be after the start.'})
        return attrs
