from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.db import IntegrityError, transaction
from rest_framework import serializers

from kaksha import country_packs

from .models import Organization, School, SubscriptionPlan, Subscription
from .provisioning import create_trial_subscription



class SchoolSerializer(serializers.ModelSerializer):
    class Meta:
        model = School
        fields = [
            'id', 'organization', 'name', 'slug', 'short_name', 'tagline',
            'description', 'established_year', 'email', 'phone', 'website',
            'address_line1', 'address_line2', 'city', 'state', 'country',
            'postal_code', 'logo', 'banner_image', 'timezone', 'language',
            'currency', 'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class SubscriptionPlanSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubscriptionPlan
        fields = [
            'id', 'name', 'slug', 'description', 'price', 'billing_period',
            'max_students', 'max_staff', 'max_storage_gb', 'features',
            'is_active', 'display_order',
        ]
        read_only_fields = ['id']


class SubscriptionSerializer(serializers.ModelSerializer):
    plan = SubscriptionPlanSerializer(read_only=True)

    class Meta:
        model = Subscription
        fields = [
            'id', 'plan', 'status', 'trial_start_date', 'trial_end_date',
            'start_date', 'end_date', 'auto_renew', 'current_students',
            'current_staff', 'current_storage_gb',
        ]
        read_only_fields = fields


class OrganizationSerializer(serializers.ModelSerializer):
    school = SchoolSerializer(read_only=True)
    subscription = SubscriptionSerializer(read_only=True)
    group_name = serializers.CharField(source='group.name', read_only=True, default=None)

    class Meta:
        model = Organization
        fields = [
            'id', 'name', 'slug', 'domain', 'email', 'phone', 'address',
            'city', 'state', 'country', 'postal_code', 'is_active',
            'is_verified', 'settings', 'school', 'subscription', 'group', 'group_name',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'group', 'created_at', 'updated_at']


def _validate_new_slug(value):
    """Shared slug rules for new tenants: lowercase, not a reserved
    subdomain, unique case-insensitively."""
    if value != value.lower():
        raise serializers.ValidationError('Use lowercase letters, numbers and hyphens only.')
    if value in getattr(settings, 'RESERVED_SUBDOMAINS', ()):
        raise serializers.ValidationError('This subdomain is reserved - try a different one.')
    if Organization.objects.filter(slug__iexact=value).exists():
        raise serializers.ValidationError('This subdomain is already taken - try a different one.')
    return value


class OrganizationCreateSerializer(serializers.Serializer):
    """
    Onboarding payload: creates an Organization + its 1:1 School in one
    call, matching how the two are actually used together everywhere else
    in the codebase.
    """
    name = serializers.CharField(max_length=255)
    slug = serializers.SlugField()
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)

    school_name = serializers.CharField(max_length=255)
    school_email = serializers.EmailField()
    school_phone = serializers.CharField(max_length=20)
    address_line1 = serializers.CharField(max_length=255)
    city = serializers.CharField(max_length=100)
    state = serializers.CharField(max_length=100)
    postal_code = serializers.CharField(max_length=20)

    def validate_slug(self, value):
        return _validate_new_slug(value)

    def create(self, validated_data):
        # Atomic: a failure after the Organization row is written must not
        # leave an orphan Organization behind.
        try:
            with transaction.atomic():
                organization = Organization.objects.create(
                    name=validated_data['name'],
                    slug=validated_data['slug'],
                    email=validated_data['email'],
                    phone=validated_data.get('phone', ''),
                )
                School.objects.create(
                    organization=organization,
                    name=validated_data['school_name'],
                    email=validated_data['school_email'],
                    phone=validated_data['school_phone'],
                    address_line1=validated_data['address_line1'],
                    city=validated_data['city'],
                    state=validated_data['state'],
                    postal_code=validated_data['postal_code'],
                )
                create_trial_subscription(organization)
        except IntegrityError:
            # Lost a race against another create with the same slug.
            raise serializers.ValidationError({'slug': ['This subdomain is already taken - try a different one.']})
        return organization


class SignupSerializer(serializers.Serializer):
    """
    Public self-serve signup: creates Organization + School + a trial
    Subscription + the school's first admin User/UserProfile, all in one
    call (see tenants/views.py SignupView, wrapped in a transaction so a
    failure partway through doesn't leave an orphaned org with no admin).
    Returns JWT tokens directly so the frontend can log the new admin in
    immediately - "ready to go" means actually logged in, not "check your
    email".
    """
    # Admin account
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100)
    email = serializers.EmailField()
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(write_only=True)

    # Organization + school details
    organization_name = serializers.CharField(max_length=255)
    slug = serializers.SlugField()
    school_name = serializers.CharField(max_length=255)
    address_line1 = serializers.CharField(max_length=255)
    city = serializers.CharField(max_length=100)
    state = serializers.CharField(max_length=100)
    postal_code = serializers.CharField(max_length=20)

    # Verified contact details. With SIGNUP_REQUIRE_VERIFICATION on (the default) the phone and BOTH tokens are
    # required: each token comes from POST /tenants/signup/code/confirm/ and proves a one-time code was entered.
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)
    email_verification = serializers.CharField(required=False, allow_blank=True, write_only=True)
    phone_verification = serializers.CharField(required=False, allow_blank=True, write_only=True)

    # Plan selection (optional - defaults to the standard trial plan)
    plan_slug = serializers.SlugField(required=False, allow_blank=True)

    # Optional notification add-on tier (key of an active NotificationTier); omitted = none.
    notification_tier = serializers.SlugField(required=False, allow_blank=True)

    # How the school takes attendance: once a day (default) or period by period. Changeable later.
    attendance_mode = serializers.ChoiceField(choices=['daily', 'period'], required=False, default='daily')

    # Country of the school (ISO code, e.g. 'AE'); sets time zone, currency, language and weekend. Default India.
    country_code = serializers.CharField(max_length=2, required=False, allow_blank=True)

    def validate_country_code(self, value):
        if not value:
            return ''
        from kaksha import country_packs
        code = country_packs.normalize_country(value)
        if not code:
            raise serializers.ValidationError('Unsupported country.')
        return code

    def validate_username(self, value):
        if User.objects.filter(username=value).exists():
            raise serializers.ValidationError('This username is already taken.')
        return value

    def validate_email(self, value):
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError('A user with this email already exists.')
        return value

    def validate_slug(self, value):
        return _validate_new_slug(value)

    def validate_password(self, value):
        validate_password(value)
        return value

    def validate(self, attrs):
        from . import signup_verification as sv
        required = sv.verification_required()
        phone = (attrs.get('phone') or '').strip()
        errors = {}
        msisdn = None
        if phone or required:
            try:
                msisdn = sv.normalise_target('phone', phone)
            except sv.CodeError as err:
                errors['phone'] = [err.message]
        rows = []
        if required and not errors:
            for channel, field, raw in (('email', 'email_verification', attrs['email']), ('phone', 'phone_verification', msisdn)):
                try:
                    rows.append(sv.redeem(attrs.get(field), channel, raw))
                except sv.CodeError as err:
                    errors[field] = [err.message]
        if errors:
            raise serializers.ValidationError(errors)
        attrs['phone'] = sv.display_phone(msisdn) if msisdn else ''
        attrs['_verification_rows'] = rows
        return attrs

    def validate_notification_tier(self, value):
        if not value or value == 'none':
            return None
        from .models import NotificationTier
        tier = NotificationTier.objects.filter(key=value, active=True).first()
        if tier is None:
            raise serializers.ValidationError('Unknown notification tier.')
        return tier

    def create(self, validated_data):
        from django.db import transaction

        with transaction.atomic():
            from . import signup_verification as sv
            rows = validated_data.get('_verification_rows') or []
            if rows and not sv.consume(rows):                  # a token can start only ONE school
                raise serializers.ValidationError({'email_verification': ['This verification was already used. Please verify again.']})
            organization = Organization.objects.create(
                name=validated_data['organization_name'],
                slug=validated_data['slug'],
                email=validated_data['email'],
            )
            if validated_data.get('country_code'):
                from .locale import apply_country_defaults
                apply_country_defaults(organization, validated_data['country_code'])
                organization.country = country_packs.PACKS[organization.country_code]['name']
                organization.save()
            School.objects.create(
                organization=organization,
                name=validated_data['school_name'],
                email=validated_data['email'],
                phone=validated_data.get('phone', ''),
                address_line1=validated_data['address_line1'],
                city=validated_data['city'],
                state=validated_data['state'],
                postal_code=validated_data['postal_code'],
            )
            create_trial_subscription(organization, plan_slug=validated_data.get('plan_slug'),
                                      notification_tier=validated_data.get('notification_tier'))
            from .provisioning import create_attendance_settings
            create_attendance_settings(organization, validated_data.get('attendance_mode', 'daily'))

            user = User.objects.create_user(
                username=validated_data['username'],
                email=validated_data['email'],
                password=validated_data['password'],
                first_name=validated_data['first_name'],
                last_name=validated_data['last_name'],
            )  # authority comes from UserProfile.role only, never is_staff
            from accounts.models import UserProfile
            UserProfile.objects.create(user=user, role='school_admin', organization=organization,
                                       phone=validated_data.get('phone', ''))

        return {'organization': organization, 'user': user}
