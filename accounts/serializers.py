"""
Serializers for Accounts App - User Management
Simplified without multi-tenancy
"""

from rest_framework import serializers
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from .models import UserProfile
from .permissions import SUPER_ADMIN, is_super_admin
from .utils import generate_username, generate_password, get_identifier_for_role


class JWTUserDetailsSerializer(serializers.ModelSerializer):
    """Custom serializer for dj-rest-auth JWT login response.
    Includes role from profile for RBAC.
    """
    role = serializers.SerializerMethodField()
    must_change_password = serializers.SerializerMethodField()
    organization = serializers.SerializerMethodField()
    student_id = serializers.SerializerMethodField()
    group_memberships = serializers.SerializerMethodField()
    platform_role = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ['pk', 'username', 'email', 'first_name', 'last_name', 'is_staff', 'is_superuser', 'role', 'must_change_password', 'organization', 'student_id', 'group_memberships', 'platform_role']
        read_only_fields = ['pk', 'is_staff', 'is_superuser', 'role', 'must_change_password', 'organization', 'student_id', 'group_memberships', 'platform_role']

    def get_platform_role(self, obj):
        """'owner' (super admin) / 'sales' / 'accounts' / 'support' / 'analyst' for company-console users, else null."""
        from platform_ops.capabilities import platform_role
        return platform_role(obj)

    def get_group_memberships(self, obj):
        """[{group_id, group_name, role}] of a group_admin's active memberships (else [])."""
        profile = getattr(obj, 'profile', None)
        if profile is None or profile.role != 'group_admin':
            return []
        from tenants.models import GroupMembership
        rows = (GroupMembership.objects.filter(user=obj, is_active=True, group__is_active=True)
                .select_related('group').order_by('group__name'))
        return [{'group_id': str(m.group_id), 'group_name': m.group.name, 'role': m.role} for m in rows]

    def get_student_id(self, obj):
        """id (string) of the Student row linked to a student-role profile, else null."""
        profile = getattr(obj, 'profile', None)
        if profile is None or profile.role != 'student':
            return None
        from academics.models import Student
        student_id = (
            Student.all_objects.filter(user_profile=profile).values_list('pk', flat=True).first()
        )
        return None if student_id is None else str(student_id)

    def get_organization(self, obj):
        """{slug, name} of the user's school (the mobile app reads this), or null."""
        try:
            org = obj.profile.organization
        except UserProfile.DoesNotExist:
            return None
        if org is None:
            return None
        return {'slug': org.slug, 'name': org.name}

    def get_role(self, obj):
        """Get role from user profile"""
        try:
            return obj.profile.role
        except UserProfile.DoesNotExist:
            # is_staff is NOT a role; only a Django superuser maps to one. Company-console staff have no school role.
            from platform_ops.capabilities import get_member
            return 'super_admin' if obj.is_superuser else ('platform_staff' if get_member(obj) else None)

    def get_must_change_password(self, obj):
        """Check if user must change password on login"""
        try:
            return obj.profile.must_change_password
        except UserProfile.DoesNotExist:
            member = getattr(obj, 'platform_member', None)
            return bool(member and member.must_change_password)


class UserSerializer(serializers.ModelSerializer):
    """Serializer for Django User model"""
    role = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'email', 'first_name', 'last_name',
            'is_active', 'is_staff', 'is_superuser', 'date_joined', 'last_login', 'role'
        ]
        read_only_fields = ['id', 'date_joined', 'last_login']
        extra_kwargs = {
            'password': {'write_only': True}
        }

    def get_role(self, obj):
        """Get role from user profile"""
        try:
            return obj.profile.role
        except UserProfile.DoesNotExist:
            # is_staff is NOT a role; only a Django superuser maps to one.
            return 'super_admin' if obj.is_superuser else None


class UserProfileSerializer(serializers.ModelSerializer):
    """Serializer for UserProfile model with nested user data"""
    pk = serializers.IntegerField(source='user.pk', read_only=True)
    username = serializers.CharField(source='user.username', read_only=True)
    email = serializers.EmailField(source='user.email', read_only=True)
    first_name = serializers.CharField(source='user.first_name', read_only=True)
    last_name = serializers.CharField(source='user.last_name', read_only=True)
    is_active = serializers.BooleanField(source='user.is_active', read_only=True)
    is_staff = serializers.BooleanField(source='user.is_staff', read_only=True)
    is_superuser = serializers.BooleanField(source='user.is_superuser', read_only=True)
    date_joined = serializers.DateTimeField(source='user.date_joined', read_only=True)
    last_login = serializers.DateTimeField(source='user.last_login', read_only=True)

    class Meta:
        model = UserProfile
        fields = [
            'id', 'pk', 'username', 'email', 'first_name', 'last_name',
            'is_active', 'is_staff', 'is_superuser', 'date_joined', 'last_login',
            'role', 'phone', 'date_of_birth', 'gender',
            'address', 'city', 'state', 'postal_code',
            'avatar', 'bio',
            'employee_id', 'department', 'designation',
            'admission_no', 'roll_no',
            'must_change_password',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'pk', 'created_at', 'updated_at']


class UserListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing users"""
    pk = serializers.IntegerField(source='user.pk', read_only=True)
    username = serializers.CharField(source='user.username', read_only=True)
    email = serializers.EmailField(source='user.email', read_only=True)
    first_name = serializers.CharField(source='user.first_name', read_only=True)
    last_name = serializers.CharField(source='user.last_name', read_only=True)
    is_active = serializers.BooleanField(source='user.is_active', read_only=True)
    is_staff = serializers.BooleanField(source='user.is_staff', read_only=True)
    is_superuser = serializers.BooleanField(source='user.is_superuser', read_only=True)
    date_joined = serializers.DateTimeField(source='user.date_joined', read_only=True)

    class Meta:
        model = UserProfile
        fields = [
            'id', 'pk', 'username', 'email', 'first_name', 'last_name',
            'is_active', 'is_staff', 'is_superuser', 'date_joined',
            'role', 'phone', 'avatar'
        ]


def _check_role_assignable(context, role):
    """Only a platform super_admin may create or assign `super_admin`."""
    if role == SUPER_ADMIN:
        request = context.get('request')
        if request is not None and not is_super_admin(request.user):
            raise serializers.ValidationError(
                'Only a platform administrator can assign the super_admin role.'
            )
    return role


class UserCreateSerializer(serializers.Serializer):
    """
    Serializer for creating new users.

    Supports auto-credential generation when auto_generate_credentials=True.
    In this mode, username and password are auto-generated based on role:
    - Parent: username from phone (parent_9876543210)
    - Staff: username from employee_id or email
    - Student: username from admission_no
    """
    # User fields
    username = serializers.CharField(max_length=150, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    password = serializers.CharField(write_only=True, min_length=8, required=False, allow_blank=True)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    is_active = serializers.BooleanField(default=True)

    # Profile fields
    role = serializers.ChoiceField(
        choices=[
            'super_admin', 'school_admin', 'school_staff', 'parent', 'student',
            'counsellor', 'clerk', 'accountant', 'nurse',
        ],
        default='student'
    )
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)
    date_of_birth = serializers.DateField(required=False, allow_null=True)
    gender = serializers.ChoiceField(
        choices=['male', 'female', 'other', ''],
        required=False,
        allow_blank=True
    )

    # Role-specific fields
    employee_id = serializers.CharField(max_length=50, required=False, allow_blank=True)
    department = serializers.CharField(max_length=100, required=False, allow_blank=True)
    designation = serializers.CharField(max_length=100, required=False, allow_blank=True)
    admission_no = serializers.CharField(max_length=50, required=False, allow_blank=True)
    roll_no = serializers.CharField(max_length=20, required=False, allow_blank=True)

    # Supervisor/Reporting structure (for staff users)
    reports_to = serializers.UUIDField(required=False, allow_null=True)

    # Auto-generation control
    auto_generate_credentials = serializers.BooleanField(default=False)

    def validate_username(self, value):
        """Check if username already exists (only if provided)"""
        if value and User.objects.filter(username=value).exists():
            raise serializers.ValidationError("Username already exists")
        return value

    def validate_email(self, value):
        """Check if email already exists (only if provided)"""
        if value and User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("Email already exists")
        return value

    def validate_role(self, value):
        return _check_role_assignable(self.context, value)

    def validate(self, data):
        """
        Validate data based on auto_generate_credentials flag.
        If auto-generation is off, username, email, and password are required.
        If auto-generation is on, role-specific identifiers are required.
        """
        auto_generate = data.get('auto_generate_credentials', False)
        role = data.get('role', 'student')

        if not auto_generate:
            # Manual mode: username, email, password required
            if not data.get('username'):
                raise serializers.ValidationError({'username': 'Username is required when not auto-generating'})
            if not data.get('email'):
                raise serializers.ValidationError({'email': 'Email is required when not auto-generating'})
            if not data.get('password'):
                raise serializers.ValidationError({'password': 'Password is required when not auto-generating'})
        else:
            # Auto-generate mode: validate role-specific identifiers
            try:
                get_identifier_for_role(role, data)
            except ValueError as e:
                raise serializers.ValidationError({'auto_generate_credentials': str(e)})

        return data

    def create(self, validated_data):
        """Create user and profile with optional auto-credential generation"""
        auto_generate = validated_data.pop('auto_generate_credentials', False)
        organization = validated_data.pop('organization', None)
        role = validated_data.get('role', 'student')

        # Store generated credentials for response
        generated_credentials = None

        if auto_generate:
            # Auto-generate username if not provided
            if not validated_data.get('username'):
                identifier = get_identifier_for_role(role, validated_data)
                validated_data['username'] = generate_username(role, identifier)

            # Auto-generate password if not provided
            if not validated_data.get('password'):
                validated_data['password'] = generate_password()

            # Store for response
            generated_credentials = {
                'username': validated_data['username'],
                'password': validated_data['password'],
            }

        # Django's is_staff/is_superuser are for platform owners ONLY.
        # Authority for everyone else comes from UserProfile.role.
        is_staff = is_superuser = role == SUPER_ADMIN

        # Create user
        user = User.objects.create_user(
            username=validated_data['username'],
            email=validated_data.get('email', ''),
            password=validated_data['password'],
            first_name=validated_data.get('first_name', ''),
            last_name=validated_data.get('last_name', ''),
            is_active=validated_data.get('is_active', True),
            is_staff=is_staff,
            is_superuser=is_superuser,
        )

        # Create profile with must_change_password=True for auto-generated credentials
        profile = UserProfile.objects.create(
            user=user,
            organization=organization,
            role=role,
            phone=validated_data.get('phone', ''),
            date_of_birth=validated_data.get('date_of_birth'),
            gender=validated_data.get('gender', ''),
            employee_id=validated_data.get('employee_id', ''),
            department=validated_data.get('department', ''),
            designation=validated_data.get('designation', ''),
            admission_no=validated_data.get('admission_no', ''),
            roll_no=validated_data.get('roll_no', ''),
            must_change_password=auto_generate,  # Force password change for auto-generated
        )

        # Set supervisor for staff users (EmployeeProfile is auto-created by signal)
        reports_to_id = validated_data.get('reports_to')
        if role in ('school_admin', 'school_staff') and reports_to_id:
            from hr.models import EmployeeProfile
            try:
                # Wait for signal to create EmployeeProfile, then update supervisor
                employee_profile = EmployeeProfile.objects.filter(user=user).first()
                if employee_profile:
                    supervisor = EmployeeProfile.objects.filter(id=reports_to_id).first()
                    if supervisor:
                        employee_profile.reports_to = supervisor
                        employee_profile.save(update_fields=['reports_to'])
            except Exception:
                pass  # Silently fail if supervisor assignment fails

        # Attach generated credentials to profile for serialization
        if generated_credentials:
            profile._generated_credentials = generated_credentials

        return profile


class UserUpdateSerializer(serializers.Serializer):
    """Serializer for updating existing users"""
    # User fields
    email = serializers.EmailField(required=False)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)

    # Profile fields
    role = serializers.ChoiceField(
        choices=[
            'super_admin', 'school_admin', 'school_staff', 'parent', 'student',
            'counsellor', 'clerk', 'accountant', 'nurse',
        ],
        required=False
    )
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)
    date_of_birth = serializers.DateField(required=False, allow_null=True)
    gender = serializers.ChoiceField(
        choices=['male', 'female', 'other', ''],
        required=False,
        allow_blank=True
    )
    address = serializers.CharField(required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    state = serializers.CharField(max_length=100, required=False, allow_blank=True)
    postal_code = serializers.CharField(max_length=20, required=False, allow_blank=True)
    bio = serializers.CharField(required=False, allow_blank=True)

    # Role-specific fields
    employee_id = serializers.CharField(max_length=50, required=False, allow_blank=True)
    department = serializers.CharField(max_length=100, required=False, allow_blank=True)
    designation = serializers.CharField(max_length=100, required=False, allow_blank=True)
    admission_no = serializers.CharField(max_length=50, required=False, allow_blank=True)
    roll_no = serializers.CharField(max_length=20, required=False, allow_blank=True)

    def validate_email(self, value):
        instance = self.instance
        qs = User.objects.filter(email__iexact=value)
        if instance is not None:
            qs = qs.exclude(pk=instance.user_id)
        if value and qs.exists():
            raise serializers.ValidationError("Email already exists")
        return value

    def validate_role(self, value):
        return _check_role_assignable(self.context, value)

    def update(self, instance, validated_data):
        """Update user and profile"""
        user = instance.user

        # Update user fields
        if 'email' in validated_data:
            user.email = validated_data['email']
        if 'first_name' in validated_data:
            user.first_name = validated_data['first_name']
        if 'last_name' in validated_data:
            user.last_name = validated_data['last_name']
        if 'is_active' in validated_data:
            user.is_active = validated_data['is_active']

        # Update is_staff/is_superuser based on role
        if 'role' in validated_data:
            role = validated_data['role']
            # Flags follow the role in BOTH directions: only super_admin has them.
            user.is_staff = user.is_superuser = role == SUPER_ADMIN
            if role != SUPER_ADMIN and instance.organization_id is None:
                # A demoted platform admin must belong to a school.
                request = self.context.get('request')
                instance.organization = getattr(request, 'organization', None)
            instance.role = role

        user.save()

        # Update profile fields
        profile_fields = [
            'phone', 'date_of_birth', 'gender', 'address', 'city',
            'state', 'postal_code', 'bio', 'employee_id', 'department',
            'designation', 'admission_no', 'roll_no'
        ]

        for field in profile_fields:
            if field in validated_data:
                setattr(instance, field, validated_data[field])

        instance.save()
        return instance


class PasswordChangeSerializer(serializers.Serializer):
    """Serializer for changing user password (by admin)"""
    password = serializers.CharField(write_only=True, min_length=8)

    def validate_password(self, value):
        validate_password(value)
        return value

    def save(self, user):
        """Set new password for user"""
        user.set_password(self.validated_data['password'])
        user.save()
        return user


class SelfPasswordChangeSerializer(serializers.Serializer):
    """Serializer for users to change their own password"""
    current_password = serializers.CharField(write_only=True, required=False)
    new_password = serializers.CharField(write_only=True, min_length=8)
    new_username = serializers.CharField(max_length=150, required=False)

    def validate_new_password(self, value):
        validate_password(value, self.context.get('user'))
        return value

    def validate_new_username(self, value):
        """Check if new username is available"""
        user = self.context.get('user')
        if value and value != user.username:
            if User.objects.filter(username=value).exclude(pk=user.pk).exists():
                raise serializers.ValidationError("Username already taken")
        return value

    def validate(self, data):
        """Validate current password if user is not forced to change"""
        user = self.context.get('user')
        profile = getattr(user, 'profile', None)
        member = getattr(user, 'platform_member', None)

        # If must_change_password is True, don't require current password
        if profile and profile.must_change_password:
            return data
        if member is not None and member.must_change_password:
            return data

        # Otherwise, require current password verification
        current_password = data.get('current_password')
        if not current_password:
            raise serializers.ValidationError({
                'current_password': 'Current password is required'
            })

        if not user.check_password(current_password):
            raise serializers.ValidationError({
                'current_password': 'Current password is incorrect'
            })

        return data

    def save(self):
        """Update password and optionally username"""
        user = self.context.get('user')
        validated_data = self.validated_data

        # Update password
        user.set_password(validated_data['new_password'])

        # Update username if provided
        if validated_data.get('new_username'):
            user.username = validated_data['new_username']

        user.save()

        # Clear must_change_password flag
        if hasattr(user, 'profile'):
            user.profile.must_change_password = False
            user.profile.save()
        member = getattr(user, 'platform_member', None)
        if member is not None and member.must_change_password:
            member.must_change_password = False
            member.save(update_fields=['must_change_password', 'updated_at'])

        return user


class RoleSerializer(serializers.Serializer):
    """Serializer for role list"""
    id = serializers.CharField()
    name = serializers.CharField()
    display_name = serializers.CharField()
    description = serializers.CharField(required=False)


class BulkUserImportSerializer(serializers.Serializer):
    """
    Serializer for bulk user import from Excel file.

    Accepts an Excel file with user data and imports all valid rows.
    Returns success/error details for each row.
    """
    file = serializers.FileField(
        help_text="Excel file (.xlsx) containing user data"
    )
    role = serializers.ChoiceField(
        choices=['school_staff', 'parent', 'student'],
        help_text="Role for all imported users"
    )
    send_sms = serializers.BooleanField(
        default=False,
        help_text="Send credentials via SMS after import"
    )

    def validate_file(self, value):
        """Validate that the file is an Excel file"""
        if not value.name.lower().endswith('.xlsx'):
            raise serializers.ValidationError(
                "Only .xlsx files are supported. Please use the template."
            )
        # Check file size (max 5MB)
        if value.size > 5 * 1024 * 1024:
            raise serializers.ValidationError(
                "File size exceeds 5MB limit."
            )
        return value


class BulkImportResultSerializer(serializers.Serializer):
    """Serializer for bulk import result"""
    total_rows = serializers.IntegerField()
    success_count = serializers.IntegerField()
    error_count = serializers.IntegerField()
    created_users = serializers.ListField(child=serializers.DictField())
    errors = serializers.ListField(child=serializers.DictField())


class UserCreateResponseSerializer(serializers.ModelSerializer):
    """
    Response serializer for user creation that includes generated credentials.
    Used when auto_generate_credentials=True to return the credentials for SMS.
    """
    pk = serializers.IntegerField(source='user.pk', read_only=True)
    username = serializers.CharField(source='user.username', read_only=True)
    email = serializers.EmailField(source='user.email', read_only=True)
    first_name = serializers.CharField(source='user.first_name', read_only=True)
    last_name = serializers.CharField(source='user.last_name', read_only=True)
    is_active = serializers.BooleanField(source='user.is_active', read_only=True)
    generated_credentials = serializers.SerializerMethodField()

    class Meta:
        model = UserProfile
        fields = [
            'id', 'pk', 'username', 'email', 'first_name', 'last_name',
            'is_active', 'role', 'phone', 'employee_id', 'admission_no',
            'must_change_password', 'generated_credentials', 'created_at'
        ]

    def get_generated_credentials(self, obj):
        """Return generated credentials if available (only on creation)"""
        return getattr(obj, '_generated_credentials', None)
