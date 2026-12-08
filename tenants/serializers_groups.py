"""Serializers for the school-group (chain) layer. See tenants/GROUPS.md."""
from django.contrib.auth.models import User
from rest_framework import serializers

from .group_services import CLONE_ITEMS
from .models import GroupMembership, Organization, SchoolGroup
from .serializers import _validate_new_slug


class SchoolGroupSerializer(serializers.ModelSerializer):
    school_count = serializers.SerializerMethodField()
    member_count = serializers.SerializerMethodField()
    schools = serializers.SerializerMethodField()

    class Meta:
        model = SchoolGroup
        fields = ['id', 'name', 'slug', 'contact_email', 'contact_phone', 'is_active',
                  'school_count', 'member_count', 'schools', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_slug(self, value):
        if value != value.lower():
            raise serializers.ValidationError('Use lowercase letters, numbers and hyphens only.')
        return value

    def get_school_count(self, obj):
        return obj.organizations.count()

    def get_member_count(self, obj):
        return obj.memberships.count()

    def get_schools(self, obj):
        return [{'id': str(o.id), 'slug': o.slug, 'name': o.name, 'is_active': o.is_active}
                for o in obj.organizations.order_by('name')]


class AttachSerializer(serializers.Serializer):
    organization = serializers.CharField(help_text='slug of the school')


class MemberSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', read_only=True)
    email = serializers.CharField(source='user.email', read_only=True)
    name = serializers.SerializerMethodField()
    must_change_password = serializers.SerializerMethodField()

    class Meta:
        model = GroupMembership
        fields = ['id', 'user_id', 'username', 'email', 'name', 'role', 'is_active',
                  'must_change_password', 'created_at']

    def get_name(self, obj):
        return obj.user.get_full_name() or obj.user.username

    def get_must_change_password(self, obj):
        profile = getattr(obj.user, 'profile', None)
        return bool(profile and profile.must_change_password)


class NewUserSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150, required=False, allow_blank=True)
    email = serializers.EmailField()
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)

    def validate_username(self, value):
        if value and User.objects.filter(username=value).exists():
            raise serializers.ValidationError('This username is already taken.')
        return value

    def validate_email(self, value):
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError('A user with this email already exists.')
        return value


class MemberAddSerializer(serializers.Serializer):
    """Add by existing `username` (must already be a group_admin account) OR create a
    brand-new group_admin account with `new_user`."""
    role = serializers.ChoiceField(choices=[GroupMembership.OWNER, GroupMembership.VIEWER])
    username = serializers.CharField(required=False, allow_blank=False)
    new_user = NewUserSerializer(required=False)
    is_active = serializers.BooleanField(required=False, default=True)

    def validate(self, attrs):
        if bool(attrs.get('username')) == bool(attrs.get('new_user')):
            raise serializers.ValidationError('Send exactly one of "username" (existing) or "new_user".')
        return attrs


class SchoolCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    slug = serializers.SlugField()
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True, default='')
    admin_username = serializers.CharField(max_length=150, required=False, allow_blank=True, default='')
    admin_email = serializers.EmailField()
    clone_from = serializers.CharField(required=False, allow_blank=True, default='')
    clone = serializers.ListField(
        child=serializers.ChoiceField(choices=list(CLONE_ITEMS)), required=False, allow_empty=True)

    def validate_slug(self, value):
        return _validate_new_slug(value)

    def validate(self, attrs):
        group = self.context['group']
        source_slug = attrs.get('clone_from') or ''
        if source_slug:
            source = Organization.objects.filter(slug=source_slug.lower(), group=group).first()
            if source is None:
                raise serializers.ValidationError(
                    {'clone_from': 'clone_from must be the slug of a school in this group.'})
            attrs['source'] = source
            attrs['clone'] = list(dict.fromkeys(attrs.get('clone') or CLONE_ITEMS))
        elif attrs.get('clone'):
            raise serializers.ValidationError({'clone': 'clone needs clone_from.'})
        else:
            attrs['clone'] = []
        return attrs
