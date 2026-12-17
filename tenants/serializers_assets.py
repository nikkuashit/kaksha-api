"""Serializers for school identity assets (see tenants/IDENTITY_ASSETS.md)."""
from rest_framework import serializers

from accounts.permissions import SCHOOL_ADMIN, SUPER_ADMIN, get_role, is_group_viewer
from kaksha.private_files import sign_file_url

from .models import SchoolAuthority

USES = SchoolAuthority.USE_CHOICES


def can_see_signature(user):
    """Signed signature URLs are for school admins and the platform super admin (a group owner acting in a
    school counts; read-only group viewers do not)."""
    return get_role(user) in (SCHOOL_ADMIN, SUPER_ADMIN) and not is_group_viewer(user)


class SchoolAuthoritySerializer(serializers.ModelSerializer):
    uses = serializers.ListField(
        child=serializers.ChoiceField(choices=USES), required=False, allow_empty=True)
    is_default = serializers.BooleanField(required=False)
    default_for = serializers.SerializerMethodField()
    has_signature = serializers.SerializerMethodField()
    signature_url = serializers.SerializerMethodField()
    signed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = SchoolAuthority
        fields = ['id', 'name', 'designation', 'uses', 'is_active', 'is_default', 'default_for',
                  'has_signature', 'signature_url', 'signed_at', 'signed_by_name',
                  'consent_confirmed_at', 'created_at', 'updated_at']
        read_only_fields = ['id', 'default_for', 'has_signature', 'signature_url', 'signed_at',
                            'signed_by_name', 'consent_confirmed_at', 'created_at', 'updated_at']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['is_default'] = instance.is_default
        return data

    def get_default_for(self, obj):
        return list(obj.default_uses or [])

    def get_has_signature(self, obj):
        return bool(obj.signature)

    def get_signature_url(self, obj):
        request = self.context.get('request')
        if not obj.signature or request is None or not can_see_signature(request.user):
            return None
        return sign_file_url(request, obj.signature)

    def get_signed_by_name(self, obj):
        user = obj.signed_by
        if user is None:
            return None
        return user.get_full_name() or user.get_username()

    def validate_name(self, value):
        value = ' '.join((value or '').split())
        if not value:
            raise serializers.ValidationError('Name is required.')
        return value

    def validate_designation(self, value):
        return ' '.join((value or '').split())

    def validate_uses(self, value):
        return [u for i, u in enumerate(value) if u not in value[:i]]  # de-duplicate, keep order
