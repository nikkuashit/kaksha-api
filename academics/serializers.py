"""
Serializers for Academics App - Students, Classes, Academic Years
"""

from kaksha.private_files import sign_file_url
from datetime import datetime
from django.utils import timezone
from rest_framework import serializers
from django.contrib.auth.models import User
from django.db import transaction, models as django_models
from accounts.models import UserProfile
from accounts.utils import generate_username, generate_password
from tenants.branding import student_email_domain
from tenants.mixins import ensure_same_organization, scope_by_organization
from .models import (
    AcademicYear, Student, Parent, StudentParent, Subject, Course,
    AttendanceSession, Attendance, AttendanceSettings,
    ExamType, Exam, GradingScale, GradeRange, StudentMark, MarkAuditLog,
    # Phase A models
    GradeType, SchoolSettings, Grade, Section,
    # Phase B models
    StudentEnrollment, StudentPhoto,
    # Phase C models
    ClassTeacher, SubjectTeacher,
    # Room Layout & Seating
    RoomLayout, Desk, SeatingAssignment,
    # Subject Overrides
    SectionSubjectOverride,
    # Exam Results & Grading
    GradingSystem, ExamResult,
    # Student Dashboard models
    Homework, HomeworkSubmission, ResultShare, LeaderboardParticipation,
)


class AcademicYearSerializer(serializers.ModelSerializer):
    """Serializer for AcademicYear model"""
    class Meta:
        model = AcademicYear
        fields = [
            'id', 'name', 'start_date', 'end_date',
            'is_current', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate(self, data):
        start = data.get('start_date', getattr(self.instance, 'start_date', None))
        end = data.get('end_date', getattr(self.instance, 'end_date', None))
        if start and end and start >= end:
            raise serializers.ValidationError({'end_date': 'End date must be after the start date.'})

        # unique (school, name): the school isn't a serializer field, so check here
        name = data.get('name')
        request = self.context.get('request')
        organization = getattr(request, 'organization', None)
        if name and organization is not None:
            duplicate = AcademicYear.all_objects.filter(organization=organization, name=name)
            if self.instance:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise serializers.ValidationError(
                    {'name': 'An academic year with this name already exists.'})
        return data


class GradeTypeSerializer(serializers.ModelSerializer):
    """Serializer for GradeType model - admin-configurable grade types"""
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    grades_count = serializers.SerializerMethodField()

    class Meta:
        model = GradeType
        fields = [
            'id', 'number', 'name', 'short_name', 'category', 'category_display',
            'display_order', 'description', 'is_active', 'grades_count',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_grades_count(self, obj):
        """Count of Grade instances using this GradeType"""
        return obj.grades.count()


class GradeTypeListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing grade types (for dropdowns)"""
    category_display = serializers.CharField(source='get_category_display', read_only=True)

    class Meta:
        model = GradeType
        fields = [
            'id', 'number', 'name', 'short_name', 'category', 'category_display',
            'display_order', 'is_active'
        ]


class StudentListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing students"""
    section_name = serializers.CharField(source='current_section.full_name', read_only=True)
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    full_name = serializers.SerializerMethodField()
    username = serializers.SerializerMethodField()
    current_photo = serializers.SerializerMethodField()
    photo_pending_approval = serializers.SerializerMethodField()

    class Meta:
        model = Student
        fields = [
            'id', 'admission_number', 'roll_number', 'first_name', 'last_name',
            'full_name', 'username', 'current_section', 'section_name',
            'academic_year', 'academic_year_name', 'gender', 'status',
            'photo', 'current_photo', 'photo_pending_approval', 'created_at', 'deleted_at'
        ]

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}"

    def get_username(self, obj):
        if obj.user_profile and obj.user_profile.user:
            return obj.user_profile.user.username
        return None

    def get_photo_pending_approval(self, obj):
        """Check if student has a photo pending approval"""
        return obj.photos.filter(status='pending').exists()

    def get_current_photo(self, obj):
        """Return current approved photo information"""
        photo = obj.photos.filter(is_current=True, status='approved').first()
        if not photo:
            return None

        request = self.context.get('request')
        image_url = None
        if photo.image:
            if request:
                image_url = sign_file_url(request, photo.image)
            else:
                image_url = sign_file_url(None, photo.image)

        return {
            'id': str(photo.id),
            'image_url': image_url,
        }


class StudentDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for student with all fields"""
    section_name = serializers.CharField(source='current_section.full_name', read_only=True)
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    full_name = serializers.SerializerMethodField()
    username = serializers.SerializerMethodField()
    email = serializers.SerializerMethodField()
    must_change_password = serializers.SerializerMethodField()
    current_photo = serializers.SerializerMethodField()
    has_current_photo = serializers.SerializerMethodField()
    photo_pending_approval = serializers.SerializerMethodField()

    class Meta:
        model = Student
        fields = [
            'id', 'admission_number', 'roll_number', 'first_name', 'last_name',
            'full_name', 'username', 'email', 'date_of_birth', 'gender',
            'phone', 'current_section', 'section_name', 'academic_year', 'academic_year_name',
            'address_line1', 'address_line2', 'city', 'state', 'country', 'postal_code',
            'admission_date', 'blood_group', 'photo', 'current_photo',
            'has_current_photo', 'photo_pending_approval', 'status',
            'must_change_password', 'created_at', 'updated_at', 'deleted_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'deleted_at']

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}"

    def get_username(self, obj):
        if obj.user_profile and obj.user_profile.user:
            return obj.user_profile.user.username
        return None

    def get_email(self, obj):
        if obj.user_profile and obj.user_profile.user:
            return obj.user_profile.user.email
        return obj.email

    def get_must_change_password(self, obj):
        if obj.user_profile:
            return obj.user_profile.must_change_password
        return False

    def get_has_current_photo(self, obj):
        """Check if student has an approved current photo"""
        return obj.photos.filter(is_current=True, status='approved').exists()

    def get_photo_pending_approval(self, obj):
        """Check if student has a photo pending approval"""
        return obj.photos.filter(status='pending').exists()

    def get_current_photo(self, obj):
        """Return current approved photo information"""
        photo = obj.photos.filter(is_current=True, status='approved').first()
        if not photo:
            return None

        request = self.context.get('request')
        image_url = None
        if photo.image:
            if request:
                image_url = sign_file_url(request, photo.image)
            else:
                image_url = sign_file_url(None, photo.image)

        return {
            'id': str(photo.id),
            'image_url': image_url,
            'uploaded_at': photo.uploaded_at.isoformat() if photo.uploaded_at else None,
        }


def _request_org(serializer):
    """The school of the request this serializer runs in (or None)."""
    request = serializer.context.get('request') if hasattr(serializer, 'context') else None
    return getattr(request, 'organization', None)


def _check_section_year(serializer, *objs):
    """Reject sections/academic years that belong to another school."""
    request = serializer.context.get('request')
    for obj in objs:
        if obj is None:
            continue
        attr = 'academic_year.organization_id' if hasattr(obj, 'academic_year_id') else 'organization_id'
        try:
            ensure_same_organization(request, obj, attr=attr)
        except serializers.ValidationError:
            raise serializers.ValidationError('Referenced record belongs to a different school.')


def _check_refs(serializer, **refs):
    """
    Validate client-supplied foreign keys belong to the request's school.
    refs: field_name=(object_or_None, dotted_attr_holding_org_id)
    """
    request = serializer.context.get('request')
    errors = {}
    for field, (obj, attr) in refs.items():
        try:
            ensure_same_organization(request, obj, attr=attr)
        except serializers.ValidationError:
            errors[field] = 'Referenced record belongs to a different school.'
    if errors:
        raise serializers.ValidationError(errors)


def _code_taken(serializer, model, code, instance=None):
    """Is `code` already used in this school (codes are unique per school)?"""
    qs = model.all_objects.filter(organization=_request_org(serializer), code=code)
    if instance is not None:
        qs = qs.exclude(pk=instance.pk)
    return qs.exists()


def get_current_academic_year(organization=None):
    """
    Get or create the current academic year based on current date.
    Format: YYYY-YYYY+1 (e.g., 2026-2027)
    """
    today = timezone.localdate()
    # Academic year typically starts in April/June in India
    # If current month >= June, use current year, else previous year
    if today.month >= 6:
        start_year = today.year
    else:
        start_year = today.year - 1

    end_year = start_year + 1
    year_name = f"{start_year}-{end_year}"

    # The year the school flagged as current wins; the date rule below is only the fallback for a school that has none
    if organization is not None:
        flagged = AcademicYear.all_objects.filter(organization=organization, is_current=True).order_by('-start_date').first()
        if flagged is not None:
            return flagged

    # Try to get existing academic year
    if organization is not None:
        years = AcademicYear.all_objects.filter(organization=organization)
    else:
        years = AcademicYear.objects.all()
    academic_year = years.filter(name=year_name).first()

    if not academic_year:
        # Create new academic year
        academic_year = AcademicYear.all_objects.create(
            organization=organization,
            name=year_name,
            start_date=datetime(start_year, 6, 1).date(),
            end_date=datetime(end_year, 5, 31).date(),
            is_current=True,
            is_active=True
        )
        # Set other academic years (of the same school) as not current
        years.exclude(id=academic_year.id).update(is_current=False)

    return academic_year


class StudentCreateSerializer(serializers.Serializer):
    """
    Serializer for creating new students with auto-generated username/password.

    - Username: auto-generated from role_identifier (student_<admission_number>)
    - Password: secure random password (8 chars)
    - Session: defaults to current academic year
    - must_change_password: True (force password change on first login)
    """
    # Required fields
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100)
    date_of_birth = serializers.DateField()
    gender = serializers.ChoiceField(choices=['male', 'female', 'other'])
    admission_number = serializers.CharField(max_length=50)
    admission_date = serializers.DateField()

    # Section and Session
    current_section = serializers.PrimaryKeyRelatedField(queryset=Section.objects.all())
    academic_year = serializers.PrimaryKeyRelatedField(
        queryset=AcademicYear.objects.all(),
        required=False,
        allow_null=True
    )

    # Optional fields
    roll_number = serializers.CharField(max_length=50, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)

    # Address
    address_line1 = serializers.CharField(max_length=255)
    address_line2 = serializers.CharField(max_length=255, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100)
    state = serializers.CharField(max_length=100)
    country = serializers.CharField(max_length=100, default='India')
    postal_code = serializers.CharField(max_length=20)

    # Other optional
    blood_group = serializers.CharField(max_length=10, required=False, allow_blank=True)

    def validate_admission_number(self, value):
        """Check if admission number already exists (within the school)"""
        org = _request_org(self)
        if Student.all_objects.filter(admission_number=value, organization=org).exists():
            raise serializers.ValidationError("Admission number already exists")
        return value

    def validate_current_section(self, value):
        _check_section_year(self, value)
        return value

    def validate_academic_year(self, value):
        _check_section_year(self, value)
        return value

    @transaction.atomic
    def create(self, validated_data):
        """Create student with auto-generated user account"""
        organization = validated_data.get('organization') or _request_org(self)
        first_name = validated_data['first_name']
        last_name = validated_data['last_name']

        # Generate username and password using centralized utility
        username = generate_username('student', validated_data['admission_number'])
        password = generate_password()

        # Get or use provided academic year
        academic_year = validated_data.get('academic_year')
        if not academic_year:
            academic_year = get_current_academic_year(organization)

        # Get email or generate placeholder
        email = validated_data.get('email', '')
        if not email:
            email = f"{username}@{student_email_domain()}"

        # Create Django User
        user = User.objects.create_user(
            username=username,
            email=email,
            password=password,
            first_name=first_name,
            last_name=last_name,
            is_active=True,
            is_staff=False,
            is_superuser=False,
        )

        # Create UserProfile (the post_save signal would create a second
        # Student, so skip it: we create the Student ourselves below)
        profile = UserProfile(
            user=user,
            role='student',
            organization=organization,
            phone=validated_data.get('phone', ''),
            date_of_birth=validated_data['date_of_birth'],
            gender=validated_data['gender'],
            admission_no=validated_data['admission_number'],
            roll_no=validated_data.get('roll_number', ''),
            address=validated_data['address_line1'],
            city=validated_data['city'],
            state=validated_data['state'],
            postal_code=validated_data['postal_code'],
            must_change_password=True,  # Force password change on first login
        )
        profile._skip_student_signal = True
        profile.save()

        # Create Student record
        student = Student.all_objects.create(
            organization=organization,
            user_profile=profile,
            current_section=validated_data['current_section'],
            academic_year=academic_year,
            admission_number=validated_data['admission_number'],
            roll_number=validated_data.get('roll_number', ''),
            first_name=first_name,
            last_name=last_name,
            date_of_birth=validated_data['date_of_birth'],
            gender=validated_data['gender'],
            email=email,
            phone=validated_data.get('phone', ''),
            address_line1=validated_data['address_line1'],
            address_line2=validated_data.get('address_line2', ''),
            city=validated_data['city'],
            state=validated_data['state'],
            country=validated_data.get('country', 'India'),
            postal_code=validated_data['postal_code'],
            admission_date=validated_data['admission_date'],
            blood_group=validated_data.get('blood_group', ''),
            status='active',
        )

        # Store generated credentials for response
        student._generated_username = username
        student._generated_password = password

        return student


class StudentUpdateSerializer(serializers.Serializer):
    """Serializer for updating student information"""
    first_name = serializers.CharField(max_length=100, required=False)
    last_name = serializers.CharField(max_length=100, required=False)
    date_of_birth = serializers.DateField(required=False)
    gender = serializers.ChoiceField(choices=['male', 'female', 'other'], required=False)

    # Section and Session
    current_section = serializers.PrimaryKeyRelatedField(
        queryset=Section.objects.all(), required=False, allow_null=True
    )
    academic_year = serializers.PrimaryKeyRelatedField(
        queryset=AcademicYear.objects.all(), required=False, allow_null=True
    )

    def validate_current_section(self, value):
        _check_section_year(self, value)
        return value

    def validate_academic_year(self, value):
        _check_section_year(self, value)
        return value

    roll_number = serializers.CharField(max_length=50, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)

    # Address
    address_line1 = serializers.CharField(max_length=255, required=False)
    address_line2 = serializers.CharField(max_length=255, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False)
    state = serializers.CharField(max_length=100, required=False)
    country = serializers.CharField(max_length=100, required=False)
    postal_code = serializers.CharField(max_length=20, required=False)

    blood_group = serializers.CharField(max_length=10, required=False, allow_blank=True)
    status = serializers.ChoiceField(
        choices=['active', 'inactive', 'graduated', 'transferred'],
        required=False
    )

    @transaction.atomic
    def update(self, instance, validated_data):
        """Update student and related user/profile"""
        # Update student fields
        for field in ['first_name', 'last_name', 'date_of_birth', 'gender',
                      'current_section', 'academic_year', 'roll_number', 'email',
                      'phone', 'address_line1', 'address_line2', 'city', 'state',
                      'country', 'postal_code', 'blood_group', 'status']:
            if field in validated_data:
                setattr(instance, field, validated_data[field])

        instance.save()

        # Update related user and profile
        if instance.user_profile:
            profile = instance.user_profile
            user = profile.user

            if 'first_name' in validated_data:
                user.first_name = validated_data['first_name']
            if 'last_name' in validated_data:
                user.last_name = validated_data['last_name']
            if 'email' in validated_data:
                user.email = validated_data['email']
            user.save()

            if 'phone' in validated_data:
                profile.phone = validated_data['phone']
            if 'date_of_birth' in validated_data:
                profile.date_of_birth = validated_data['date_of_birth']
            if 'gender' in validated_data:
                profile.gender = validated_data['gender']
            if 'roll_number' in validated_data:
                profile.roll_no = validated_data['roll_number']
            if 'address_line1' in validated_data:
                profile.address = validated_data['address_line1']
            if 'city' in validated_data:
                profile.city = validated_data['city']
            if 'state' in validated_data:
                profile.state = validated_data['state']
            if 'postal_code' in validated_data:
                profile.postal_code = validated_data['postal_code']
            profile.save()

        return instance


class StudentCreateResponseSerializer(serializers.ModelSerializer):
    """Response serializer for student creation with generated credentials"""
    section_name = serializers.CharField(source='current_section.full_name', read_only=True)
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    full_name = serializers.SerializerMethodField()
    username = serializers.SerializerMethodField()
    generated_password = serializers.SerializerMethodField()
    must_change_password = serializers.SerializerMethodField()

    class Meta:
        model = Student
        fields = [
            'id', 'admission_number', 'roll_number', 'first_name', 'last_name',
            'full_name', 'username', 'generated_password', 'email',
            'current_section', 'section_name', 'academic_year', 'academic_year_name',
            'gender', 'status', 'must_change_password', 'created_at'
        ]

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}"

    def get_username(self, obj):
        return getattr(obj, '_generated_username', None) or (
            obj.user_profile.user.username if obj.user_profile else None
        )

    def get_generated_password(self, obj):
        # Only return password on creation
        return getattr(obj, '_generated_password', None)

    def get_must_change_password(self, obj):
        return True


class ParentSerializer(serializers.ModelSerializer):
    """Serializer for Parent model"""
    full_name = serializers.SerializerMethodField()
    student_names = serializers.SerializerMethodField()

    class Meta:
        model = Parent
        fields = [
            'id', 'first_name', 'last_name', 'full_name', 'relation',
            'email', 'phone', 'alternate_phone', 'occupation',
            'organization_name', 'address_line1', 'address_line2',
            'city', 'state', 'country', 'postal_code', 'photo',
            'is_primary_contact', 'is_active', 'student_names',
            'created_at', 'updated_at', 'deleted_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'deleted_at']

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}"

    def get_student_names(self, obj):
        return [
            f"{s.first_name} {s.last_name}"
            for s in obj.students.all()
        ]


class SubjectSerializer(serializers.ModelSerializer):
    """Serializer for Subject model"""
    class Meta:
        model = Subject
        fields = ['id', 'name', 'code', 'description', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_code(self, value):
        if _code_taken(self, Subject, value, self.instance):
            raise serializers.ValidationError('A subject with this code already exists.')
        return value


class CourseSerializer(serializers.ModelSerializer):
    """Serializer for Course model"""
    section_name = serializers.CharField(source='section.full_name', read_only=True)
    subject_name = serializers.CharField(source='subject.name', read_only=True)
    teacher_name = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)

    class Meta:
        model = Course
        fields = [
            'id', 'section', 'section_name', 'subject', 'subject_name',
            'teacher', 'teacher_name', 'academic_year', 'academic_year_name',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_teacher_name(self, obj):
        if obj.teacher:
            return obj.teacher.full_name
        return None

    def validate(self, attrs):
        _check_refs(
            self,
            section=(attrs.get('section'), 'academic_year.organization_id'),
            subject=(attrs.get('subject'), 'organization_id'),
            teacher=(attrs.get('teacher'), 'organization_id'),
            academic_year=(attrs.get('academic_year'), 'organization_id'),
        )
        return super().validate(attrs)


# =============================================================================
# ATTENDANCE SERIALIZERS
# =============================================================================

class AttendanceSessionSerializer(serializers.ModelSerializer):
    """Serializer for AttendanceSession model"""
    class Meta:
        model = AttendanceSession
        fields = [
            'id', 'name', 'code', 'start_time', 'end_time',
            'display_order', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_code(self, value):
        if _code_taken(self, AttendanceSession, value, self.instance):
            raise serializers.ValidationError('An attendance session with this code already exists.')
        return value


class AttendanceSerializer(serializers.ModelSerializer):
    """Serializer for Attendance model"""
    student_name = serializers.SerializerMethodField()
    student_roll_no = serializers.CharField(source='student.roll_number', read_only=True)
    section_name = serializers.CharField(source='section.full_name', read_only=True)
    session_name = serializers.CharField(source='session.name', read_only=True)
    period_name = serializers.CharField(source='period.name', read_only=True, default=None)
    marked_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Attendance
        fields = [
            'id', 'student', 'student_name', 'student_roll_no',
            'section', 'section_name', 'academic_year',
            'session', 'session_name', 'period', 'period_name', 'date', 'status', 'remarks',
            'marked_by', 'marked_by_name', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'marked_by', 'period', 'created_at', 'updated_at']

    def validate(self, attrs):
        _check_refs(
            self,
            student=(attrs.get('student'), 'organization_id'),
            section=(attrs.get('section'), 'academic_year.organization_id'),
            academic_year=(attrs.get('academic_year'), 'organization_id'),
            session=(attrs.get('session'), 'organization_id'),
        )
        return super().validate(attrs)

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_marked_by_name(self, obj):
        if obj.marked_by:
            return obj.marked_by.full_name
        return None


class AttendanceCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating single attendance record"""
    class Meta:
        model = Attendance
        fields = [
            'student', 'section', 'academic_year',
            'session', 'period', 'date', 'status', 'remarks'
        ]

    def validate(self, attrs):
        _check_refs(
            self,
            student=(attrs.get('student'), 'organization_id'),
            section=(attrs.get('section'), 'academic_year.organization_id'),
            academic_year=(attrs.get('academic_year'), 'organization_id'),
            session=(attrs.get('session'), 'organization_id'),
            period=(attrs.get('period'), 'organization_id'),
        )
        request = self.context.get('request')
        section = attrs.get('section')
        if request is not None and section is not None and getattr(request, 'organization', None):
            from . import attendance_modes
            period = attrs.get('period')
            _p, error, _code = attendance_modes.resolve_marking_period(
                request, request.organization, section, attrs['date'], period.id if period else None)
            if error:
                raise serializers.ValidationError({'period': error} if 'period' in error.lower() else error)
        return super().validate(attrs)

    def create(self, validated_data):
        # Set marked_by from request context
        request = self.context.get('request')
        if request and hasattr(request, 'user'):
            try:
                validated_data['marked_by'] = request.user.profile
            except Exception:
                pass
        return super().create(validated_data)


class BulkAttendanceRecordSerializer(serializers.Serializer):
    """Serializer for individual record in bulk attendance"""
    student_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=['present', 'absent', 'late', 'excused'])
    remarks = serializers.CharField(required=False, allow_blank=True, default='')


class BulkAttendanceSerializer(serializers.Serializer):
    """Serializer for bulk attendance marking"""
    section_id = serializers.UUIDField()
    date = serializers.DateField()
    session_id = serializers.UUIDField(required=False, allow_null=True)
    period = serializers.UUIDField(required=False, allow_null=True)
    attendance_records = BulkAttendanceRecordSerializer(many=True)

    def validate_section_id(self, value):
        request = self.context.get('request')
        qs = Section.objects.all()
        if request is not None:
            qs = scope_by_organization(qs, request, 'academic_year__organization')
        if not qs.filter(id=value).exists():
            raise serializers.ValidationError("Section not found")
        return value

    def validate_session_id(self, value):
        request = self.context.get('request')
        qs = AttendanceSession.objects.all()
        if request is not None:
            qs = scope_by_organization(qs, request)
        if value and not qs.filter(id=value).exists():
            raise serializers.ValidationError("Session not found")
        return value

    def validate_attendance_records(self, value):
        if not value:
            raise serializers.ValidationError("At least one attendance record is required")
        return value


class AttendanceSettingsSerializer(serializers.ModelSerializer):
    """Serializer for AttendanceSettings model"""
    class Meta:
        model = AttendanceSettings
        fields = [
            'id', 'low_attendance_threshold', 'allow_backdated_entry',
            'max_backdated_days', 'notify_parents_on_absent',
            'mode', 'daily_present_threshold_percent', 'mode_changed_at',
            'created_at', 'updated_at'
        ]
        # The mode is switched through attendance-settings/current/ (warning + audit)
        read_only_fields = ['id', 'mode', 'mode_changed_at', 'created_at', 'updated_at']


class AttendanceAnalyticsSerializer(serializers.Serializer):
    """Serializer for attendance analytics response"""
    period = serializers.DictField()
    total_students = serializers.IntegerField()
    total_working_days = serializers.IntegerField()
    average_attendance_percentage = serializers.DecimalField(max_digits=5, decimal_places=2)
    daily_breakdown = serializers.ListField()
    status_distribution = serializers.DictField()


class StudentAttendanceReportSerializer(serializers.Serializer):
    """Serializer for individual student attendance report"""
    student_id = serializers.UUIDField()
    student_name = serializers.CharField()
    roll_number = serializers.CharField()
    class_name = serializers.CharField()
    period = serializers.DictField()
    total_days = serializers.IntegerField()
    present_days = serializers.IntegerField()
    absent_days = serializers.IntegerField()
    late_days = serializers.IntegerField()
    excused_days = serializers.IntegerField()
    attendance_percentage = serializers.DecimalField(max_digits=5, decimal_places=2)
    monthly_breakdown = serializers.ListField()
    is_below_threshold = serializers.BooleanField()


class LowAttendanceStudentSerializer(serializers.Serializer):
    """Serializer for low attendance alert"""
    student_id = serializers.UUIDField()
    student_name = serializers.CharField()
    roll_number = serializers.CharField()
    class_name = serializers.CharField()
    attendance_percentage = serializers.DecimalField(max_digits=5, decimal_places=2)
    absent_days = serializers.IntegerField()
    threshold = serializers.DecimalField(max_digits=5, decimal_places=2)


# =============================================================================
# GRADES / ASSESSMENT SERIALIZERS
# =============================================================================

class ExamTypeSerializer(serializers.ModelSerializer):
    """Serializer for ExamType model"""
    class Meta:
        model = ExamType
        fields = [
            'id', 'name', 'code', 'description', 'default_max_marks',
            'weightage', 'display_order', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class GradeRangeSerializer(serializers.ModelSerializer):
    """Serializer for GradeRange model"""
    class Meta:
        model = GradeRange
        fields = [
            'id', 'grade', 'min_percentage', 'max_percentage',
            'grade_point', 'description'
        ]
        read_only_fields = ['id']


class GradingScaleSerializer(serializers.ModelSerializer):
    """Serializer for GradingScale model"""
    ranges = GradeRangeSerializer(many=True, read_only=True)

    class Meta:
        model = GradingScale
        fields = [
            'id', 'name', 'description', 'is_default', 'is_active',
            'ranges', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class ExamListSerializer(serializers.ModelSerializer):
    """Serializer for listing exams"""
    exam_type_name = serializers.CharField(source='exam_type.name', read_only=True)
    grade_name = serializers.CharField(source='grade.name', read_only=True)
    section_name = serializers.SerializerMethodField()
    subject_name = serializers.CharField(source='subject.name', read_only=True)
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    scope = serializers.SerializerMethodField()
    marks_entered_count = serializers.SerializerMethodField()
    total_students = serializers.SerializerMethodField()

    class Meta:
        model = Exam
        fields = [
            'id', 'name', 'exam_type', 'exam_type_name',
            'academic_year', 'academic_year_name',
            'grade', 'grade_name', 'section', 'section_name',
            'scope', 'subject', 'subject_name',
            'max_marks', 'passing_marks', 'exam_date',
            'is_published', 'is_locked', 'is_active',
            'marks_entered_count', 'total_students',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_section_name(self, obj):
        if obj.section:
            return obj.section.full_name
        return None

    def get_scope(self, obj):
        """Returns 'grade' if exam applies to all sections, 'section' if section-specific."""
        return 'section' if obj.section else 'grade'

    def get_marks_entered_count(self, obj):
        return obj.marks.exclude(marks_obtained__isnull=True).count()

    def get_total_students(self, obj):
        if obj.section:
            return obj.section.students.filter(status='active').count()
        # Grade-level exam: count students across all sections
        if obj.grade:
            from .models import StudentEnrollment
            return StudentEnrollment.objects.filter(
                grade=obj.grade,
                is_current=True,
                section__isnull=False,
            ).count()
        return 0


class ExamDetailSerializer(ExamListSerializer):
    """Detailed serializer for exam with marks"""
    marks = serializers.SerializerMethodField()

    class Meta(ExamListSerializer.Meta):
        fields = ExamListSerializer.Meta.fields + ['marks']

    def get_marks(self, obj):
        marks = obj.marks.select_related('student').all()
        return StudentMarkSerializer(marks, many=True).data


class ExamCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating exams (grade-level or section-specific)"""
    class Meta:
        model = Exam
        fields = [
            'exam_type', 'academic_year', 'grade', 'section', 'subject',
            'name', 'max_marks', 'passing_marks', 'exam_date'
        ]
        extra_kwargs = {
            'section': {'required': False, 'allow_null': True},
        }

    def validate(self, data):
        grade = data.get('grade')
        section = data.get('section')

        request = self.context.get('request')
        ensure_same_organization(request, data.get('exam_type'), data.get('subject'))
        ensure_same_organization(request, data.get('academic_year'))
        ensure_same_organization(request, grade, section, attr='academic_year.organization_id')
        if grade and section and section.grade_id != grade.id:
            raise serializers.ValidationError({'section': 'Section does not belong to the selected grade.'})
        max_marks = data.get('max_marks')
        passing = data.get('passing_marks')
        if max_marks is not None and max_marks <= 0:
            raise serializers.ValidationError({'max_marks': 'Maximum marks must be positive.'})
        if passing is not None and (passing < 0 or (max_marks is not None and passing > max_marks)):
            raise serializers.ValidationError({'passing_marks': 'Passing marks must be between 0 and maximum marks.'})

        # Auto-fill grade from section if not provided
        if not grade and section:
            data['grade'] = section.grade
        elif not grade and not section:
            raise serializers.ValidationError(
                {"grade": "Either grade or section must be provided."}
            )

        # Check for duplicate exam
        filters = {
            'exam_type': data['exam_type'],
            'academic_year': data['academic_year'],
            'grade': data.get('grade'),
            'subject': data['subject'],
        }
        if section:
            # Section-specific exam
            filters['section'] = section
            if Exam.objects.filter(**filters).exists():
                raise serializers.ValidationError(
                    "An exam with this type, year, grade, section, and subject already exists."
                )
        else:
            # Grade-level exam (section is null)
            filters['section__isnull'] = True
            if Exam.objects.filter(**filters).exists():
                raise serializers.ValidationError(
                    "A grade-level exam with this type, year, grade, and subject already exists."
                )
        return data


class StudentMarkSerializer(serializers.ModelSerializer):
    """Serializer for StudentMark model"""
    student_name = serializers.SerializerMethodField()
    roll_number = serializers.CharField(source='student.roll_number', read_only=True)
    entered_by_name = serializers.SerializerMethodField()

    class Meta:
        model = StudentMark
        fields = [
            'id', 'exam', 'student', 'student_name', 'roll_number',
            'marks_obtained', 'is_absent', 'percentage', 'grade',
            'status', 'remarks', 'entered_by', 'entered_by_name',
            'submitted_at', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'percentage', 'grade', 'entered_by',
            'submitted_at', 'created_at', 'updated_at'
        ]

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_entered_by_name(self, obj):
        if obj.entered_by:
            return obj.entered_by.full_name
        return None


class StudentMarkCreateUpdateSerializer(serializers.ModelSerializer):
    """Serializer for creating/updating student marks"""
    class Meta:
        model = StudentMark
        fields = ['exam', 'student', 'marks_obtained', 'is_absent', 'status', 'remarks']

    def validate(self, data):
        exam = data.get('exam') or (self.instance.exam if self.instance else None)
        marks = data.get('marks_obtained')
        is_absent = data.get('is_absent', False)

        request = self.context.get('request')
        ensure_same_organization(request, data.get('student'))
        ensure_same_organization(request, data.get('exam'), attr='academic_year.organization_id')
        # A locked or published exam is final: no new marks, no edits
        for checked in {e.pk: e for e in (exam, self.instance.exam if self.instance else None) if e}.values():
            if checked.is_locked:
                raise serializers.ValidationError({'exam': 'This exam is locked and marks cannot be edited.'})
            if checked.is_published:
                raise serializers.ValidationError({'exam': 'This exam is published and marks cannot be edited.'})

        if not is_absent and marks is not None:
            if marks < 0:
                raise serializers.ValidationError({"marks_obtained": "Marks cannot be negative"})
            if exam and marks > exam.max_marks:
                raise serializers.ValidationError({
                    "marks_obtained": f"Marks cannot exceed maximum marks ({exam.max_marks})"
                })

        return data

    def create(self, validated_data):
        request = self.context.get('request')
        if request and hasattr(request, 'user'):
            try:
                validated_data['entered_by'] = request.user.profile
            except Exception:
                pass
        # A soft-deleted mark for the same exam/student is revived instead of colliding with it
        gone = StudentMark.all_objects.filter(
            exam=validated_data.get('exam'), student=validated_data.get('student'),
            deleted_at__isnull=False).first()
        if gone is not None:
            gone.deleted_at = None
            gone.deleted_by = None
            for key, value in validated_data.items():
                setattr(gone, key, value)
            gone.save()
            return gone
        return super().create(validated_data)

    def update(self, instance, validated_data):
        request = self.context.get('request')

        # Create audit log before update
        old_marks = instance.marks_obtained
        old_grade = instance.grade

        instance = super().update(instance, validated_data)

        # Create audit log if marks changed
        if old_marks != instance.marks_obtained:
            changed_by = None
            if request and hasattr(request, 'user'):
                try:
                    changed_by = request.user.profile
                except Exception:
                    pass

            MarkAuditLog.objects.create(
                student_mark=instance,
                old_marks=old_marks,
                new_marks=instance.marks_obtained,
                old_grade=old_grade,
                new_grade=instance.grade,
                changed_by=changed_by
            )

        return instance


class BulkMarkEntrySerializer(serializers.Serializer):
    """Serializer for individual mark in bulk entry"""
    student_id = serializers.UUIDField()
    marks_obtained = serializers.DecimalField(
        max_digits=5, decimal_places=2,
        required=False, allow_null=True
    )
    is_absent = serializers.BooleanField(default=False)
    status = serializers.ChoiceField(
        choices=['draft', 'submitted'],
        default='draft',
        required=False
    )
    remarks = serializers.CharField(required=False, allow_blank=True, default='')


class BulkMarksSerializer(serializers.Serializer):
    """Serializer for bulk marks entry"""
    exam_id = serializers.UUIDField()
    marks = BulkMarkEntrySerializer(many=True)


# =============================================================================
# EXAM RESULT SERIALIZERS (FR82, FR83)
# =============================================================================

class GradingSystemSerializer(serializers.ModelSerializer):
    """Serializer for GradingSystem model (FR84)"""
    class Meta:
        model = GradingSystem
        fields = [
            'id', 'name', 'grade_name', 'min_percentage', 'max_percentage',
            'grade_point', 'description', 'is_default', 'is_active',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class ExamResultSerializer(serializers.ModelSerializer):
    """Serializer for ExamResult model (FR82, FR83)"""
    student_name = serializers.SerializerMethodField()
    student_admission_number = serializers.CharField(
        source='student.admission_number',
        read_only=True
    )
    exam_type_name = serializers.CharField(
        source='exam_type.name',
        read_only=True
    )
    student_roll_number = serializers.CharField(source='student.roll_number', read_only=True)
    section_name = serializers.SerializerMethodField()

    class Meta:
        model = ExamResult
        fields = [
            'id', 'student', 'student_name', 'student_admission_number', 'student_roll_number',
            'exam_type', 'exam_type_name', 'academic_year', 'section', 'section_name',
            'total_marks_obtained', 'total_max_marks', 'percentage', 'grade', 'rank',
            'is_published', 'published_at', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'total_marks_obtained', 'total_max_marks', 'percentage',
            'grade', 'rank', 'published_at', 'created_at', 'updated_at'
        ]

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_section_name(self, obj):
        return obj.section.full_name if obj.section else None

    def validate_exam_id(self, value):
        try:
            exam = Exam.objects.get(id=value)
            if exam.is_locked:
                raise serializers.ValidationError("This exam is locked and cannot be edited")
        except Exam.DoesNotExist:
            raise serializers.ValidationError("Exam not found")
        return value

    def validate_marks(self, value):
        if not value:
            raise serializers.ValidationError("At least one mark entry is required")
        return value


class MarkAuditLogSerializer(serializers.ModelSerializer):
    """Serializer for MarkAuditLog model"""
    changed_by_name = serializers.SerializerMethodField()
    student_name = serializers.SerializerMethodField()
    exam_name = serializers.CharField(source='student_mark.exam.name', read_only=True)

    class Meta:
        model = MarkAuditLog
        fields = [
            'id', 'student_mark', 'student_name', 'exam_name',
            'old_marks', 'new_marks', 'old_grade', 'new_grade',
            'reason', 'changed_by', 'changed_by_name', 'created_at'
        ]
        read_only_fields = ['id', 'created_at']

    def get_changed_by_name(self, obj):
        if obj.changed_by:
            return obj.changed_by.full_name
        return None

    def get_student_name(self, obj):
        student = obj.student_mark.student
        return f"{student.first_name} {student.last_name}"


class ClassPerformanceAnalyticsSerializer(serializers.Serializer):
    """Serializer for class performance analytics"""
    class_id = serializers.UUIDField()
    class_name = serializers.CharField()
    subject_id = serializers.UUIDField(required=False)
    subject_name = serializers.CharField(required=False)
    exam_type_id = serializers.UUIDField(required=False)
    exam_type_name = serializers.CharField(required=False)
    total_students = serializers.IntegerField()
    students_appeared = serializers.IntegerField()
    average = serializers.DecimalField(max_digits=5, decimal_places=2)
    highest = serializers.DecimalField(max_digits=5, decimal_places=2)
    lowest = serializers.DecimalField(max_digits=5, decimal_places=2)
    pass_percentage = serializers.DecimalField(max_digits=5, decimal_places=2)
    grade_distribution = serializers.ListField()


class SubjectComparisonSerializer(serializers.Serializer):
    """Serializer for subject-wise comparison"""
    subject_id = serializers.UUIDField()
    subject_name = serializers.CharField()
    average = serializers.DecimalField(max_digits=5, decimal_places=2)
    highest = serializers.DecimalField(max_digits=5, decimal_places=2)
    lowest = serializers.DecimalField(max_digits=5, decimal_places=2)
    students_count = serializers.IntegerField()


class StudentProgressSerializer(serializers.Serializer):
    """Serializer for student progress over time"""
    student_id = serializers.UUIDField()
    student_name = serializers.CharField()
    class_name = serializers.CharField()
    exams = serializers.ListField()


class GradeDistributionSerializer(serializers.Serializer):
    """Serializer for grade distribution"""
    grade = serializers.CharField()
    count = serializers.IntegerField()
    percentage = serializers.DecimalField(max_digits=5, decimal_places=2)


# =============================================================================
# STUDENT ADMISSION WITH PARENT LINKING SERIALIZERS
# =============================================================================

class ParentInputSerializer(serializers.Serializer):
    """Serializer for parent input during student admission"""
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100)
    relation = serializers.ChoiceField(choices=['father', 'mother', 'guardian'])
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=20)
    alternate_phone = serializers.CharField(max_length=20, required=False, allow_blank=True)
    occupation = serializers.CharField(max_length=100, required=False, allow_blank=True)
    organization_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    is_primary_contact = serializers.BooleanField(default=False)
    # Optional consent captured on the admission form (notification hub). Absent = unchanged; true = opted in;
    # false = declined. Source is recorded as 'admission'.
    whatsapp_opt_in = serializers.BooleanField(required=False, allow_null=True)
    sms_opt_in = serializers.BooleanField(required=False, allow_null=True)
    voice_opt_in = serializers.BooleanField(required=False, allow_null=True)


def _capture_admission_consent(parent, parent_data):
    from notifications.hub.consent import capture_consent
    capture_consent(parent, whatsapp=parent_data.get('whatsapp_opt_in'), sms=parent_data.get('sms_opt_in'),
                    voice=parent_data.get('voice_opt_in'), source='admission')


class StudentAdmissionSerializer(serializers.Serializer):
    """
    Serializer for student admission with parent account creation.

    Creates:
    - Student record with user account
    - Parent records with user accounts (auto-generated credentials)
    - StudentParent junction records for linking

    All operations are atomic - failure rolls back everything.

    Accepts two parent formats:
    - parents: [{first_name, last_name, relation, phone, ...}]  (array)
    - parent_info: {first_name, last_name, relation, phone, ...} (single object, convenience)
    If both provided, parents takes precedence.

    admission_number and admission_date are auto-generated if not provided.
    Address fields are optional — empty strings used as defaults.
    """
    # Student fields (required)
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(max_length=100)
    date_of_birth = serializers.DateField()
    gender = serializers.ChoiceField(choices=['male', 'female', 'other'], required=False, allow_blank=True)
    admission_number = serializers.CharField(max_length=50, required=False, allow_blank=True)
    admission_date = serializers.DateField(required=False, allow_null=True)

    # Section and Session
    current_section = serializers.PrimaryKeyRelatedField(queryset=Section.objects.all())
    academic_year = serializers.PrimaryKeyRelatedField(
        queryset=AcademicYear.objects.all(),
        required=False,
        allow_null=True
    )

    # Optional student fields
    roll_number = serializers.CharField(max_length=50, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)

    # Address (all optional — auto-default to empty)
    address_line1 = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')
    address = serializers.CharField(max_length=255, required=False, allow_blank=True)  # alias for address_line1
    address_line2 = serializers.CharField(max_length=255, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    state = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    country = serializers.CharField(max_length=100, default='India')
    postal_code = serializers.CharField(max_length=20, required=False, allow_blank=True, default='')
    pincode = serializers.CharField(max_length=20, required=False, allow_blank=True)  # alias for postal_code

    # Other
    blood_group = serializers.CharField(max_length=10, required=False, allow_blank=True)

    # Admission category (optional): RTE quota and social category. RTE is recorded on the welfare admission tag.
    is_rte = serializers.BooleanField(required=False, default=False)
    rte_reference_no = serializers.CharField(max_length=60, required=False, allow_blank=True, default='')
    social_category = serializers.ChoiceField(
        choices=['general', 'sc', 'st', 'obc', 'ews', 'other'], required=False, allow_blank=True, default='')

    # Parent information — accepts array or single object
    parents = ParentInputSerializer(many=True, required=False)
    parent_info = ParentInputSerializer(required=False)
    create_parent_account = serializers.BooleanField(required=False, default=True)
    create_parent_accounts = serializers.BooleanField(default=True)

    # Link existing parent (by ID)
    link_existing_parent = serializers.UUIDField(required=False, allow_null=True)

    def _generate_admission_number(self):
        """Auto-generate admission number from SchoolSettings prefix + sequence."""
        from .models import SchoolSettings
        from datetime import datetime

        year = timezone.localdate().year
        org = _request_org(self)
        settings = SchoolSettings.all_objects.filter(organization=org).first()
        prefix = settings.admission_number_prefix if settings else 'SVP'
        year_prefix = f"{prefix}{str(year)[-2:]}"

        # Numeric (not lexical) maximum, so the sequence keeps counting past 999
        last_sequence = 0
        numbers = Student.all_objects.filter(
            organization=org, admission_number__startswith=year_prefix
        ).values_list('admission_number', flat=True)
        for number in numbers:
            try:
                last_sequence = max(last_sequence, int(number[len(year_prefix):]))
            except ValueError:
                continue

        return f"{year_prefix}{last_sequence + 1:03d}"

    def validate_admission_number(self, value):
        """Check if admission number already exists in the school (only if provided)."""
        if value and Student.all_objects.filter(
            admission_number=value, organization=_request_org(self)
        ).exists():
            raise serializers.ValidationError("Admission number already exists")
        return value

    def validate_current_section(self, value):
        _check_section_year(self, value)
        return value

    def validate_academic_year(self, value):
        _check_section_year(self, value)
        return value

    def validate(self, data):
        """Normalize parent data and address aliases."""
        from datetime import date

        # Auto-generate admission_number if not provided
        if not data.get('admission_number'):
            data['admission_number'] = self._generate_admission_number()

        # Default admission_date to today
        if not data.get('admission_date'):
            data['admission_date'] = date.today()

        # Normalize address aliases: address → address_line1, pincode → postal_code
        if data.get('address') and not data.get('address_line1'):
            data['address_line1'] = data['address']
        if data.get('pincode') and not data.get('postal_code'):
            data['postal_code'] = data['pincode']

        # Ensure address_line1 has a default
        if not data.get('address_line1'):
            data['address_line1'] = ''

        if data.get('is_rte') and not (data.get('rte_reference_no') or '').strip():
            raise serializers.ValidationError({'rte_reference_no': 'The RTE reference number is required for an RTE admission.'})

        # Normalize parent data: parent_info (single) → parents (array)
        parents = data.get('parents')
        parent_info = data.get('parent_info')

        if not parents and parent_info:
            # Single parent_info → wrap in list
            parents = [parent_info]
            data['parents'] = parents

        # Normalize create_parent_accounts from create_parent_account alias
        if 'create_parent_account' in data:
            data['create_parent_accounts'] = data['create_parent_account']

        # The same phone twice in one payload would link one parent twice
        phones = [p['phone'] for p in (data.get('parents') or [])]
        if len(phones) != len(set(phones)):
            raise serializers.ValidationError({'parents': 'Each parent must have a different phone number'})

        # If linking existing parent, parents array is not required
        if data.get('link_existing_parent'):
            if not parents:
                data['parents'] = []
        elif not parents:
            raise serializers.ValidationError({
                'parents': 'At least one parent is required (via parents array or parent_info object)'
            })

        # Ensure primary contact is set
        if data.get('parents'):
            primary_contacts = [p for p in data['parents'] if p.get('is_primary_contact')]
            if not primary_contacts:
                data['parents'][0]['is_primary_contact'] = True

        return data

    @transaction.atomic
    def create(self, validated_data):
        """Create student with parent accounts"""
        # Note: generate_username, generate_password imported at module level

        parents_data = validated_data.pop('parents', [])
        create_parent_accounts = validated_data.pop('create_parent_accounts', True)
        link_existing_parent = validated_data.pop('link_existing_parent', None)
        # Pop alias fields that are not on the model
        validated_data.pop('parent_info', None)
        validated_data.pop('create_parent_account', None)
        validated_data.pop('address', None)
        validated_data.pop('pincode', None)
        category = {
            'rte': True if validated_data.pop('is_rte', False) else None,
            'rte_reference_no': (validated_data.pop('rte_reference_no', '') or '').strip(),
            'social_category': validated_data.pop('social_category', '') or '',
        }

        organization = validated_data.get('organization') or _request_org(self)

        # Get or create academic year
        academic_year = validated_data.get('academic_year')
        if not academic_year:
            academic_year = get_current_academic_year(organization)

        first_name = validated_data['first_name']
        last_name = validated_data['last_name']

        # Generate student username and password
        student_username = generate_username('student', validated_data['admission_number'])
        student_password = generate_password()

        # Get email or generate placeholder
        student_email = validated_data.get('email', '')
        if not student_email:
            student_email = f"{student_username}@{student_email_domain()}"

        # Create Django User for student
        student_user = User.objects.create_user(
            username=student_username,
            email=student_email,
            password=student_password,
            first_name=first_name,
            last_name=last_name,
            is_active=True,
            is_staff=False,
        )

        # Build profile kwargs — only include fields that have values
        profile_kwargs = {
            'user': student_user,
            'role': 'student',
            'organization': organization,
            'phone': validated_data.get('phone', ''),
            'admission_no': validated_data['admission_number'],
            'roll_no': validated_data.get('roll_number', ''),
            'address': validated_data.get('address_line1', ''),
            'city': validated_data.get('city', ''),
            'state': validated_data.get('state', ''),
            'postal_code': validated_data.get('postal_code', ''),
            'must_change_password': True,
        }
        if validated_data.get('date_of_birth'):
            profile_kwargs['date_of_birth'] = validated_data['date_of_birth']
        if validated_data.get('gender'):
            profile_kwargs['gender'] = validated_data['gender']

        # Create UserProfile for student
        # Set flag to prevent post_save signal from auto-creating a duplicate Student
        student_profile = UserProfile(**profile_kwargs)
        student_profile._skip_student_signal = True
        student_profile.save()

        # Create Student record
        student = Student.all_objects.create(
            organization=organization,
            user_profile=student_profile,
            current_section=validated_data['current_section'],
            academic_year=academic_year,
            admission_number=validated_data['admission_number'],
            roll_number=validated_data.get('roll_number', ''),
            first_name=first_name,
            last_name=last_name,
            date_of_birth=validated_data['date_of_birth'],
            gender=validated_data.get('gender', ''),
            email=student_email,
            phone=validated_data.get('phone', ''),
            address_line1=validated_data.get('address_line1', ''),
            address_line2=validated_data.get('address_line2', ''),
            city=validated_data.get('city', ''),
            state=validated_data.get('state', ''),
            country=validated_data.get('country', 'India'),
            postal_code=validated_data.get('postal_code', ''),
            admission_date=validated_data['admission_date'],
            blood_group=validated_data.get('blood_group', ''),
            status='active',
        )

        from .student_import import _apply_category
        _apply_category(student, organization, {k: v for k, v in category.items() if v not in (None, '')})

        # Store generated credentials
        student._generated_username = student_username
        student._generated_password = student_password
        student._parent_credentials = []

        # Create parent accounts
        for parent_data in parents_data:
            parent_phone = parent_data['phone']
            parent_email = parent_data.get('email', '')

            # Check if parent with same phone already exists
            existing_parent = Parent.all_objects.filter(
                phone=parent_phone, organization=organization
            ).first()

            if existing_parent:
                # Link existing parent to this student
                StudentParent.objects.create(
                    student=student,
                    parent=existing_parent,
                    is_primary=parent_data.get('is_primary_contact', False)
                )
                _capture_admission_consent(existing_parent, parent_data)
                # Add to credentials list (no new account created)
                student._parent_credentials.append({
                    'parent_id': str(existing_parent.id),
                    'name': f"{existing_parent.first_name} {existing_parent.last_name}",
                    'relation': existing_parent.relation,
                    'phone': existing_parent.phone,
                    'existing_account': True,
                    'username': existing_parent.user_profile.user.username if existing_parent.user_profile else None,
                })
            else:
                # Create new parent with account
                if create_parent_accounts:
                    parent_username = generate_username('parent', parent_phone)
                    parent_password = generate_password()

                    # Create user for parent
                    parent_user = User.objects.create_user(
                        username=parent_username,
                        email=parent_email,
                        password=parent_password,
                        first_name=parent_data['first_name'],
                        last_name=parent_data['last_name'],
                        is_active=True,
                        is_staff=False,
                    )

                    # Create UserProfile for parent
                    # Set flag to prevent post_save signal from auto-creating a duplicate Parent
                    parent_profile = UserProfile(
                        user=parent_user,
                        role='parent',
                        organization=organization,
                        phone=parent_phone,
                        must_change_password=True,
                    )
                    parent_profile._skip_parent_signal = True
                    parent_profile.save()
                else:
                    parent_profile = None
                    parent_username = None
                    parent_password = None

                # Create Parent record
                parent = Parent.all_objects.create(
                    organization=organization,
                    user_profile=parent_profile,
                    first_name=parent_data['first_name'],
                    last_name=parent_data['last_name'],
                    relation=parent_data['relation'],
                    email=parent_email,
                    phone=parent_phone,
                    alternate_phone=parent_data.get('alternate_phone', ''),
                    occupation=parent_data.get('occupation', ''),
                    organization_name=parent_data.get('organization_name', ''),
                    # Use student's address for parent
                    address_line1=validated_data.get('address_line1', ''),
                    address_line2=validated_data.get('address_line2', ''),
                    city=validated_data.get('city', ''),
                    state=validated_data.get('state', ''),
                    country=validated_data.get('country', 'India'),
                    postal_code=validated_data.get('postal_code', ''),
                    is_primary_contact=parent_data.get('is_primary_contact', False),
                    is_active=True,
                )

                # Link parent to student
                StudentParent.objects.create(
                    student=student,
                    parent=parent,
                    is_primary=parent_data.get('is_primary_contact', False)
                )
                _capture_admission_consent(parent, parent_data)

                # Add to credentials list
                student._parent_credentials.append({
                    'parent_id': str(parent.id),
                    'name': f"{parent.first_name} {parent.last_name}",
                    'relation': parent.relation,
                    'phone': parent_phone,
                    'existing_account': False,
                    'username': parent_username,
                    'password': parent_password,
                })

        # Handle link_existing_parent (by parent ID)
        if link_existing_parent:
            try:
                existing = Parent.all_objects.get(pk=link_existing_parent, organization=organization)
                StudentParent.objects.create(
                    student=student,
                    parent=existing,
                    is_primary=True,
                )
                student._parent_credentials.append({
                    'parent_id': str(existing.id),
                    'name': f"{existing.first_name} {existing.last_name}",
                    'relation': existing.relation,
                    'phone': existing.phone,
                    'existing_account': True,
                    'username': existing.user_profile.user.username if existing.user_profile else None,
                })
            except Parent.DoesNotExist:
                pass  # Silently skip if parent not found

        return student


class StudentAdmissionResponseSerializer(serializers.ModelSerializer):
    """Response serializer for student admission with all created credentials"""
    section_name = serializers.CharField(source='current_section.full_name', read_only=True)
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    full_name = serializers.SerializerMethodField()
    student_credentials = serializers.SerializerMethodField()
    parent_credentials = serializers.SerializerMethodField()

    class Meta:
        model = Student
        fields = [
            'id', 'admission_number', 'roll_number', 'first_name', 'last_name',
            'full_name', 'email', 'current_section', 'section_name',
            'academic_year', 'academic_year_name', 'gender', 'status',
            'student_credentials', 'parent_credentials', 'created_at'
        ]

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}"

    def get_student_credentials(self, obj):
        return {
            'username': getattr(obj, '_generated_username', None),
            'password': getattr(obj, '_generated_password', None),
            'must_change_password': True,
        }

    def get_parent_credentials(self, obj):
        return getattr(obj, '_parent_credentials', [])


# =============================================================================
# PHASE A: ACADEMIC STRUCTURE SERIALIZERS
# =============================================================================

# NOTE: The following serializers are for Phase A models (SchoolSettings, Grade, Section)
# These models need to be created in models.py first, then uncomment the imports above.
# Current model references use string notation as placeholders.

class SchoolSettingsSerializer(serializers.ModelSerializer):
    """
    Base serializer for SchoolSettings model.
    Read-only for most users, writable only by admin.
    """
    current_academic_year_name = serializers.CharField(
        source='current_academic_year.name',
        read_only=True
    )

    class Meta:
        model = SchoolSettings
        fields = [
            'id', 'school_name', 'school_short_name', 'email', 'phone', 'address',
            'admission_number_prefix', 'current_academic_year',
            'current_academic_year_name', 'roll_number_sort_by',
            'report_card_board', 'report_card_language',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_admission_number_prefix(self, value):
        if not value.isalpha():
            raise serializers.ValidationError("Admission number prefix must contain only letters")
        if len(value) > 10:
            raise serializers.ValidationError("Admission number prefix must be 10 characters or less")
        return value.upper()

    def validate_current_academic_year(self, value):
        ensure_same_organization(self.context.get('request'), value)
        return value


class SchoolSettingsUpdateSerializer(serializers.ModelSerializer):
    """
    Update serializer for SchoolSettings.
    Admin-only writable fields with validation.
    """

    class Meta:
        model = SchoolSettings
        fields = [
            'admission_number_prefix', 'current_academic_year',
            'roll_number_sort_by',
        ]

    def validate_admission_number_prefix(self, value):
        """Validate admission number prefix format"""
        if not value.isalpha():
            raise serializers.ValidationError(
                "Admission number prefix must contain only letters"
            )
        if len(value) > 10:
            raise serializers.ValidationError(
                "Admission number prefix must be 10 characters or less"
            )
        return value.upper()



class AcademicYearListSerializer(serializers.ModelSerializer):
    """Minimal serializer for academic year list views"""
    is_current_label = serializers.SerializerMethodField()

    class Meta:
        model = AcademicYear
        fields = [
            'id', 'name', 'start_date', 'end_date',
            'is_current', 'is_current_label', 'is_active'
        ]

    def get_is_current_label(self, obj):
        return 'Current' if obj.is_current else ''


class AcademicYearDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for academic year with statistics"""
    total_students = serializers.SerializerMethodField()
    total_sections = serializers.SerializerMethodField()
    total_grades = serializers.SerializerMethodField()

    class Meta:
        model = AcademicYear
        fields = [
            'id', 'name', 'start_date', 'end_date',
            'is_current', 'is_active', 'total_students',
            'total_sections', 'total_grades',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_total_students(self, obj):
        """Count active students in this academic year"""
        return obj.students.filter(status='active').count()

    def get_total_sections(self, obj):
        """Count active sections in this academic year"""
        # Will use Section model when available
        return 0  # Placeholder

    def get_total_grades(self, obj):
        """Count distinct grades in this academic year"""
        # Will use Grade model when available
        return 0  # Placeholder


class AcademicYearCreateUpdateSerializer(serializers.ModelSerializer):
    """
    Create/Update serializer for AcademicYear with validation.
    Ensures only one academic year can be is_current=True at a time.
    """

    class Meta:
        model = AcademicYear
        fields = [
            'name', 'start_date', 'end_date', 'is_current', 'is_active'
        ]

    def validate_name(self, value):
        """Validate academic year name format (YYYY-YY)"""
        import re
        pattern = r'^\d{4}-\d{2}$'
        if not re.match(pattern, value):
            raise serializers.ValidationError(
                "Academic year name must be in format YYYY-YY (e.g., 2025-26)"
            )
        return value

    def validate(self, data):
        """Validate date ranges and current year logic"""
        start_date = data.get('start_date')
        end_date = data.get('end_date')

        if start_date and end_date:
            if start_date >= end_date:
                raise serializers.ValidationError({
                    'end_date': 'End date must be after start date'
                })

            # Check for overlapping academic years
            from django.db.models import Q
            overlapping = AcademicYear.objects.filter(
                Q(start_date__lte=end_date, end_date__gte=start_date)
            )
            if self.instance:
                overlapping = overlapping.exclude(pk=self.instance.pk)

            if overlapping.exists():
                raise serializers.ValidationError(
                    "Academic year dates overlap with existing academic year"
                )

        return data

    @transaction.atomic
    def create(self, validated_data):
        """Create academic year, ensuring only one is_current"""
        is_current = validated_data.get('is_current', False)

        if is_current:
            # Set all other academic years to not current
            AcademicYear.objects.filter(is_current=True).update(is_current=False)

        return super().create(validated_data)

    @transaction.atomic
    def update(self, instance, validated_data):
        """Update academic year, ensuring only one is_current"""
        is_current = validated_data.get('is_current', instance.is_current)

        if is_current and not instance.is_current:
            # Setting this year as current, unset others
            AcademicYear.objects.filter(is_current=True).exclude(pk=instance.pk).update(is_current=False)

        return super().update(instance, validated_data)


class GradeListSerializer(serializers.ModelSerializer):
    """Minimal serializer for grade list views"""
    section_count = serializers.SerializerMethodField()
    student_count = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    subject_count = serializers.SerializerMethodField()
    pool_count = serializers.SerializerMethodField()
    is_section_less = serializers.SerializerMethodField()

    class Meta:
        model = Grade
        fields = [
            'id', 'number', 'name', 'description', 'academic_year', 'academic_year_name',
            'section_count', 'student_count', 'subject_count',
            'pool_count', 'is_section_less',
            'display_order', 'is_active',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_subject_count(self, obj):
        """Count subjects for this grade"""
        return obj.subjects.count()

    def get_section_count(self, obj):
        """Count active sections for this grade"""
        return obj.sections.filter(is_active=True).count()

    def get_student_count(self, obj):
        """Count active students across all sections of this grade"""
        total = 0
        for section in obj.sections.filter(is_active=True):
            total += section.students.filter(status='active').count()
        return total

    def get_pool_count(self, obj):
        """Count students enrolled in grade but not yet assigned to a section"""
        return obj.pool_count

    def get_is_section_less(self, obj):
        """Whether this grade uses a single default section (section-less class)"""
        return obj.is_section_less


class GradeDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for grade with nested subjects and sections"""
    subjects = SubjectSerializer(many=True, read_only=True)
    sections = serializers.SerializerMethodField()
    section_count = serializers.SerializerMethodField()
    total_capacity = serializers.SerializerMethodField()
    total_students = serializers.SerializerMethodField()
    capacity_utilization = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    pool_count = serializers.SerializerMethodField()
    is_section_less = serializers.SerializerMethodField()

    class Meta:
        model = Grade
        fields = [
            'id', 'number', 'name', 'description', 'academic_year', 'academic_year_name',
            'subjects', 'sections', 'section_count', 'total_capacity',
            'total_students', 'capacity_utilization',
            'pool_count', 'is_section_less',
            'display_order', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_sections(self, obj):
        """Get all sections for this grade"""
        sections = obj.sections.filter(is_active=True).order_by('name')
        from .serializers import SectionListSerializer  # Avoid circular import
        return SectionListSerializer(sections, many=True).data

    def get_section_count(self, obj):
        return obj.sections.filter(is_active=True).count()

    def get_total_capacity(self, obj):
        """Sum capacity across all sections (only those with room layouts)"""
        sections = obj.sections.filter(is_active=True)
        return sum(s.capacity for s in sections if s.capacity is not None)

    def get_total_students(self, obj):
        """Count students across all sections"""
        total = 0
        for section in obj.sections.filter(is_active=True):
            total += section.students.filter(status='active').count()
        return total

    def get_capacity_utilization(self, obj):
        """Calculate percentage of capacity used"""
        total_capacity = self.get_total_capacity(obj)
        total_students = self.get_total_students(obj)

        if total_capacity == 0:
            return 0.0

        return round((total_students / total_capacity) * 100, 2)

    def get_pool_count(self, obj):
        return obj.pool_count

    def get_is_section_less(self, obj):
        return obj.is_section_less


class GradeCreateUpdateSerializer(serializers.ModelSerializer):
    """Create/Update serializer for Grade with validation"""
    subjects = serializers.PrimaryKeyRelatedField(
        queryset=Subject.objects.all(),
        many=True,
        required=False
    )

    class Meta:
        model = Grade
        fields = ['number', 'name', 'description', 'academic_year', 'subjects', 'display_order', 'is_active']

    def validate_number(self, value):
        """Validate grade number against existing GradeTypes"""
        from .models import GradeType
        if not GradeType.objects.filter(number=value, is_active=True).exists():
            valid_numbers = list(GradeType.objects.filter(is_active=True).order_by('number').values_list('number', flat=True))
            raise serializers.ValidationError(
                f"Invalid grade number. Valid options are: {valid_numbers}"
            )
        return value

    def validate(self, data):
        """Check for duplicate grade numbers within same academic year"""
        number = data.get('number')
        academic_year = data.get('academic_year')
        if number and academic_year:
            existing = Grade.objects.filter(number=number, academic_year=academic_year)
            if self.instance:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.exists():
                raise serializers.ValidationError({
                    'number': f"Grade {number} already exists for this academic year"
                })
        return data


class SectionListSerializer(serializers.ModelSerializer):
    """Minimal serializer for section list views"""
    grade_name = serializers.CharField(source='grade.name', read_only=True)
    grade_number = serializers.IntegerField(source='grade.number', read_only=True)
    full_name = serializers.SerializerMethodField()
    class_teacher_name = serializers.SerializerMethodField()
    student_count = serializers.SerializerMethodField()
    capacity = serializers.SerializerMethodField()
    capacity_utilization = serializers.SerializerMethodField()
    is_default = serializers.BooleanField(read_only=True)
    has_subject_overrides = serializers.SerializerMethodField()

    class Meta:
        model = Section
        fields = [
            'id', 'grade', 'grade_number', 'grade_name', 'name',
            'full_name', 'capacity', 'class_teacher', 'class_teacher_name',
            'student_count', 'capacity_utilization', 'academic_year',
            'is_default', 'has_subject_overrides', 'is_active'
        ]

    def get_capacity(self, obj):
        """Return capacity from room layout (None if no layout assigned)"""
        return obj.capacity

    def get_full_name(self, obj):
        """Return full section name, using model property"""
        return obj.full_name

    def get_class_teacher_name(self, obj):
        """Return class teacher full name"""
        if obj.class_teacher:
            return obj.class_teacher.full_name
        return None

    def get_student_count(self, obj):
        """Count active students in this section"""
        return obj.students.filter(status='active').count()

    def get_capacity_utilization(self, obj):
        """Calculate capacity utilization percentage"""
        if not obj.capacity or obj.capacity == 0:
            return 0.0
        student_count = self.get_student_count(obj)
        return round((student_count / obj.capacity) * 100, 2)

    def get_has_subject_overrides(self, obj):
        return obj.has_subject_overrides


class SectionDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for section with nested grade info and students"""
    grade_info = serializers.SerializerMethodField()
    class_teacher_info = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(
        source='academic_year.name',
        read_only=True
    )
    full_name = serializers.SerializerMethodField()
    student_count = serializers.SerializerMethodField()
    students = serializers.SerializerMethodField()
    capacity = serializers.SerializerMethodField()
    capacity_utilization = serializers.SerializerMethodField()
    capacity_status = serializers.SerializerMethodField()
    is_default = serializers.BooleanField(read_only=True)
    has_subject_overrides = serializers.SerializerMethodField()

    class Meta:
        model = Section
        fields = [
            'id', 'grade', 'grade_info', 'name', 'full_name',
            'capacity', 'class_teacher', 'class_teacher_info',
            'room_number', 'academic_year', 'academic_year_name',
            'student_count', 'students', 'capacity_utilization',
            'capacity_status', 'is_default', 'has_subject_overrides',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_capacity(self, obj):
        """Return capacity from room layout (None if no layout assigned)"""
        return obj.capacity

    def get_full_name(self, obj):
        return obj.full_name

    def get_has_subject_overrides(self, obj):
        return obj.has_subject_overrides

    def get_grade_info(self, obj):
        """Return nested grade information"""
        return {
            'id': str(obj.grade.id),
            'number': obj.grade.number,
            'name': obj.grade.name
        }

    def get_class_teacher_info(self, obj):
        """Return nested class teacher information"""
        if not obj.class_teacher:
            return None
        return {
            'id': str(obj.class_teacher.id),
            'full_name': obj.class_teacher.full_name,
            'email': obj.class_teacher.user.email if obj.class_teacher.user else None,
            'phone': obj.class_teacher.phone
        }

    def get_student_count(self, obj):
        return obj.students.filter(status='active').count()

    def get_students(self, obj):
        """Return list of students in this section"""
        students = obj.students.filter(status='active').order_by('roll_number', 'first_name', 'last_name')
        return StudentListSerializer(students, many=True).data

    def get_capacity_utilization(self, obj):
        """Calculate capacity utilization percentage"""
        if not obj.capacity or obj.capacity == 0:
            return 0.0

        student_count = self.get_student_count(obj)
        return round((student_count / obj.capacity) * 100, 2)

    def get_capacity_status(self, obj):
        """Return capacity status (available, full, overcapacity)"""
        if not obj.capacity:
            return 'unknown'

        utilization = self.get_capacity_utilization(obj)

        if utilization >= 100:
            return 'full' if utilization == 100 else 'overcapacity'
        elif utilization >= 90:
            return 'near_full'
        else:
            return 'available'


class SectionCreateUpdateSerializer(serializers.ModelSerializer):
    """Create/Update serializer for Section with validation"""

    class Meta:
        model = Section
        fields = [
            'grade', 'name', 'class_teacher',
            'room_number', 'room_layout', 'academic_year', 'is_active'
        ]

    def validate_name(self, value):
        """Validate section name (A-Z)"""
        if not value.isalpha() or len(value) != 1:
            raise serializers.ValidationError(
                "Section name must be a single letter (A-Z)"
            )
        value = value.upper()
        return value

    def validate(self, data):
        """Validate unique section per grade and academic year"""
        grade = data.get('grade')
        name = data.get('name')
        academic_year = data.get('academic_year')

        if grade and name and academic_year:
            existing = Section.objects.filter(
                grade=grade,
                name=name,
                academic_year=academic_year
            )
            if self.instance:
                existing = existing.exclude(pk=self.instance.pk)

            if existing.exists():
                raise serializers.ValidationError(
                    f"Section {name} already exists for Grade {grade.number} in academic year {academic_year.name}"
                )

        return data

    def validate_class_teacher(self, value):
        """Validate that class teacher is not already assigned to another section"""
        if value:
            # Check if teacher is already a class teacher for another section
            existing_assignment = Section.objects.filter(
                class_teacher=value,
                is_active=True
            )
            if self.instance:
                existing_assignment = existing_assignment.exclude(pk=self.instance.pk)

            if existing_assignment.exists():
                section = existing_assignment.first()
                raise serializers.ValidationError(
                    f"This teacher is already the class teacher for Section "
                    f"{section.grade.number}{section.name}"
                )

        return value


# =============================================================================
# GRADE AND SECTION UNIFIED SERIALIZERS (For ViewSets)
# =============================================================================

class _SchoolScopedPKField(serializers.PrimaryKeyRelatedField):
    """
    PrimaryKeyRelatedField that only accepts rows of the request's school.
    (A class-level `Model.objects.all()` is filtered by whichever school was
    active the moment the module was imported, so it must not be reused.)
    """
    def get_queryset(self):
        from tenants.mixins import scope_by_organization
        model = self.queryset.model
        queryset = getattr(model, 'all_objects', model._default_manager).all()
        request = self.context.get('request')
        return scope_by_organization(queryset, request) if request is not None else queryset


class GradeSerializer(serializers.ModelSerializer):
    """
    Unified Grade serializer for ViewSet operations.
    Handles both read (list/detail) and write (create/update) operations.
    """
    subjects = SubjectSerializer(many=True, read_only=True)
    subject_ids = _SchoolScopedPKField(
        queryset=Subject.objects.all(),
        many=True,
        required=False,
        write_only=True,
        source='subjects'
    )
    sections = serializers.SerializerMethodField()
    section_count = serializers.SerializerMethodField()
    student_count = serializers.SerializerMethodField()
    subject_count = serializers.SerializerMethodField()
    total_capacity = serializers.SerializerMethodField()
    capacity_utilization = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    pool_count = serializers.SerializerMethodField()
    is_section_less = serializers.SerializerMethodField()

    class Meta:
        model = Grade
        fields = [
            'id', 'number', 'name', 'description', 'academic_year', 'academic_year_name',
            'subjects', 'subject_ids', 'sections', 'section_count', 'student_count',
            'subject_count', 'total_capacity', 'capacity_utilization',
            'pool_count', 'is_section_less',
            'display_order', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_sections(self, obj):
        """Get all active sections for this grade"""
        sections = obj.sections.filter(is_active=True).order_by('name')
        return SectionListSerializer(sections, many=True).data

    def get_section_count(self, obj):
        return obj.sections.filter(is_active=True).count()

    def get_student_count(self, obj):
        """Count students across all sections"""
        total = 0
        for section in obj.sections.filter(is_active=True):
            total += section.students.filter(status='active').count()
        return total

    def get_subject_count(self, obj):
        return obj.subjects.count()

    def get_total_capacity(self, obj):
        """Sum capacity across all sections (only those with room layouts)"""
        sections = obj.sections.filter(is_active=True)
        return sum(s.capacity for s in sections if s.capacity is not None)

    def get_capacity_utilization(self, obj):
        """Calculate percentage of capacity used"""
        total_capacity = self.get_total_capacity(obj)
        total_students = self.get_student_count(obj)
        if total_capacity == 0:
            return 0.0
        return round((total_students / total_capacity) * 100, 2)

    def get_pool_count(self, obj):
        return obj.pool_count

    def get_is_section_less(self, obj):
        return obj.is_section_less

    def validate_number(self, value):
        """Validate grade number against existing GradeTypes"""
        from .models import GradeType
        if not GradeType.objects.filter(number=value, is_active=True).exists():
            valid_numbers = list(GradeType.objects.filter(is_active=True).order_by('number').values_list('number', flat=True))
            raise serializers.ValidationError(
                f"Invalid grade number. Valid options are: {valid_numbers}"
            )
        return value

    def validate(self, data):
        """Check for duplicate grade numbers within same academic year"""
        number = data.get('number')
        academic_year = data.get('academic_year')
        request = self.context.get('request')
        ensure_same_organization(request, academic_year)
        for subject in data.get('subjects') or []:
            ensure_same_organization(request, subject)
        if number and academic_year:
            existing = Grade.objects.filter(number=number, academic_year=academic_year)
            if self.instance:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.exists():
                raise serializers.ValidationError({
                    'number': f"Grade {number} already exists for this academic year"
                })
        return data


class SectionSerializer(serializers.ModelSerializer):
    """
    Unified Section serializer for ViewSet operations.
    Handles both read (list/detail) and write (create/update) operations.
    """
    grade_info = serializers.SerializerMethodField()
    grade_name = serializers.CharField(source='grade.name', read_only=True)
    grade_number = serializers.IntegerField(source='grade.number', read_only=True)
    class_teacher_info = serializers.SerializerMethodField()
    class_teacher_name = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    full_name = serializers.SerializerMethodField()
    student_count = serializers.SerializerMethodField()
    capacity = serializers.SerializerMethodField()
    capacity_utilization = serializers.SerializerMethodField()
    capacity_status = serializers.SerializerMethodField()
    room_layout_info = serializers.SerializerMethodField()
    is_default = serializers.BooleanField(read_only=True)
    has_subject_overrides = serializers.SerializerMethodField()

    class Meta:
        model = Section
        fields = [
            'id', 'grade', 'grade_info', 'grade_name', 'grade_number',
            'name', 'full_name', 'capacity', 'room_number',
            'room_layout', 'room_layout_info',
            'class_teacher', 'class_teacher_info', 'class_teacher_name',
            'academic_year', 'academic_year_name',
            'student_count', 'capacity_utilization', 'capacity_status',
            'is_default', 'has_subject_overrides',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_full_name(self, obj):
        """Return full section name, using model property"""
        return obj.full_name

    def get_has_subject_overrides(self, obj):
        return obj.has_subject_overrides

    def get_capacity(self, obj):
        """Return capacity from room layout (None if no layout assigned)"""
        return obj.capacity

    def get_grade_info(self, obj):
        """Return nested grade information"""
        return {
            'id': str(obj.grade.id),
            'number': obj.grade.number,
            'name': obj.grade.name
        }

    def get_class_teacher_info(self, obj):
        """Return nested class teacher information"""
        if not obj.class_teacher:
            return None
        return {
            'id': str(obj.class_teacher.id),
            'full_name': obj.class_teacher.full_name,
            'email': obj.class_teacher.user.email if obj.class_teacher.user else None,
            'phone': obj.class_teacher.phone
        }

    def get_class_teacher_name(self, obj):
        """Return class teacher full name"""
        if obj.class_teacher:
            return obj.class_teacher.full_name
        return None

    def get_student_count(self, obj):
        """Count active students in this section"""
        return obj.students.filter(status='active').count()

    def get_capacity_utilization(self, obj):
        """Calculate capacity utilization percentage"""
        if not obj.capacity or obj.capacity == 0:
            return 0.0
        student_count = self.get_student_count(obj)
        return round((student_count / obj.capacity) * 100, 2)

    def get_capacity_status(self, obj):
        """Return capacity status (available, full, overcapacity)"""
        if not obj.capacity:
            return 'unknown'
        utilization = self.get_capacity_utilization(obj)
        if utilization >= 100:
            return 'full' if utilization == 100 else 'overcapacity'
        elif utilization >= 90:
            return 'near_full'
        else:
            return 'available'

    def get_room_layout_info(self, obj):
        """Return nested room layout information"""
        if not obj.room_layout:
            return None
        return {
            'id': str(obj.room_layout.id),
            'name': obj.room_layout.name,
            'rows': obj.room_layout.rows,
            'columns': obj.room_layout.columns,
            'total_seats': obj.room_layout.total_seats,
        }

    def validate_name(self, value):
        """Validate section name (A-Z). Skip validation for default sections."""
        # Default sections use special naming — don't validate
        if self.instance and self.instance.is_default:
            return value
        if not value.isalpha() or len(value) != 1:
            raise serializers.ValidationError(
                "Section name must be a single letter (A-Z)"
            )
        return value.upper()

    def validate(self, data):
        """Validate unique section per grade and academic year"""
        grade = data.get('grade')
        name = data.get('name')
        academic_year = data.get('academic_year')

        request = self.context.get('request')
        ensure_same_organization(request, academic_year, data.get('room_layout'),
                                 data.get('class_teacher'))
        ensure_same_organization(request, grade, attr='academic_year.organization_id')

        if grade and name and academic_year:
            existing = Section.objects.filter(
                grade=grade,
                name=name,
                academic_year=academic_year
            )
            if self.instance:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.exists():
                raise serializers.ValidationError(
                    f"Section {name} already exists for Grade {grade.number} in academic year {academic_year.name}"
                )

        return data

    def validate_class_teacher(self, value):
        """Validate that class teacher is not already assigned to another section"""
        if value:
            existing_assignment = Section.objects.filter(
                class_teacher=value,
                is_active=True
            )
            if self.instance:
                existing_assignment = existing_assignment.exclude(pk=self.instance.pk)
            if existing_assignment.exists():
                section = existing_assignment.first()
                raise serializers.ValidationError(
                    f"This teacher is already the class teacher for Section "
                    f"{section.grade.number}{section.name}"
                )
        return value


class SectionSubjectOverrideSerializer(serializers.ModelSerializer):
    """Serializer for SectionSubjectOverride model"""
    subject_name = serializers.CharField(source='subject.name', read_only=True)
    section_name = serializers.SerializerMethodField()
    override_type_display = serializers.CharField(
        source='get_override_type_display', read_only=True
    )
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = SectionSubjectOverride
        fields = [
            'id', 'section', 'section_name',
            'subject', 'subject_name',
            'override_type', 'override_type_display',
            'reason', 'created_by', 'created_by_name',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_by', 'created_at', 'updated_at']

    def get_section_name(self, obj):
        return obj.section.full_name

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.full_name
        return None

    def create(self, validated_data):
        request = self.context.get('request')
        if request and hasattr(request.user, 'profile'):
            validated_data['created_by'] = request.user.profile
        return super().create(validated_data)


# =============================================================================
# PHASE B: STUDENT CORE SERIALIZERS (Enrollment & Photo Management)
# =============================================================================

class StudentEnrollmentSerializer(serializers.ModelSerializer):
    """Serializer for StudentEnrollment model"""
    student_name = serializers.SerializerMethodField()
    grade_name = serializers.SerializerMethodField()
    section_name = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    enrolled_by_name = serializers.SerializerMethodField()
    allocation_status = serializers.SerializerMethodField()

    class Meta:
        from .models import StudentEnrollment
        model = StudentEnrollment
        fields = [
            'id', 'student', 'student_name',
            'grade', 'grade_name', 'section', 'section_name',
            'allocation_status',
            'academic_year', 'academic_year_name', 'roll_number',
            'enrolled_date', 'exit_date', 'status', 'is_current',
            'enrolled_by', 'enrolled_by_name', 'notes',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate(self, attrs):
        _check_refs(
            self,
            student=(attrs.get('student'), 'organization_id'),
            section=(attrs.get('section'), 'academic_year.organization_id'),
            grade=(attrs.get('grade'), 'academic_year.organization_id'),
            academic_year=(attrs.get('academic_year'), 'organization_id'),
            enrolled_by=(attrs.get('enrolled_by'), 'organization_id'),
        )
        return super().validate(attrs)

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_grade_name(self, obj):
        if obj.grade:
            return obj.grade.name
        return None

    def get_section_name(self, obj):
        if obj.section:
            return obj.section.full_name
        return None

    def get_allocation_status(self, obj):
        """Returns 'allocated' if section assigned, 'pool' if in class pool."""
        return 'allocated' if obj.section else 'pool'

    def get_enrolled_by_name(self, obj):
        if obj.enrolled_by:
            return obj.enrolled_by.full_name
        return None


class StudentEnrollmentCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating StudentEnrollment records"""
    class Meta:
        from .models import StudentEnrollment
        model = StudentEnrollment
        fields = [
            'student', 'grade', 'section', 'academic_year', 'roll_number',
            'enrolled_date', 'status', 'notes'
        ]
        extra_kwargs = {
            'section': {'required': False, 'allow_null': True},
        }

    def validate(self, data):
        grade = data.get('grade')
        section = data.get('section')

        _check_refs(
            self,
            student=(data.get('student'), 'organization_id'),
            section=(section, 'academic_year.organization_id'),
            grade=(grade, 'academic_year.organization_id'),
            academic_year=(data.get('academic_year'), 'organization_id'),
        )

        # Auto-fill grade from section if not provided
        if not grade and section:
            data['grade'] = section.grade
        elif not grade and not section:
            raise serializers.ValidationError(
                {"grade": "Either grade or section must be provided."}
            )

        # Validate section belongs to grade
        if section and grade and section.grade_id != grade.id:
            raise serializers.ValidationError(
                {"section": "Section does not belong to the specified grade."}
            )

        return data

    def create(self, validated_data):
        from .models import StudentEnrollment
        # Set enrolled_by from request context
        request = self.context.get('request')
        if request and hasattr(request.user, 'profile'):
            validated_data['enrolled_by'] = request.user.profile

        # Set is_current to True by default
        validated_data.setdefault('is_current', True)

        enrollment = StudentEnrollment.objects.create(**validated_data)

        # Update student's current_section only if section is assigned
        student = enrollment.student
        if enrollment.is_current and enrollment.section:
            student.current_section = enrollment.section
            student.save(update_fields=['current_section'])

        return enrollment


class StudentPhotoSerializer(serializers.ModelSerializer):
    """Serializer for StudentPhoto model"""
    student_name = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    uploaded_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        from .models import StudentPhoto
        model = StudentPhoto
        fields = [
            'id', 'student', 'student_name', 'academic_year', 'academic_year_name',
            'image', 'file_size', 'width', 'height',
            'status', 'status_display', 'is_current',
            'uploaded_by', 'uploaded_by_name', 'uploaded_at',
            'approved_by', 'approved_by_name', 'approved_at',
            'rejection_reason', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'file_size', 'width', 'height', 'uploaded_at',
            'approved_at', 'created_at', 'updated_at'
        ]

    def validate(self, attrs):
        _check_refs(
            self,
            student=(attrs.get('student'), 'organization_id'),
            academic_year=(attrs.get('academic_year'), 'organization_id'),
            uploaded_by=(attrs.get('uploaded_by'), 'organization_id'),
            approved_by=(attrs.get('approved_by'), 'organization_id'),
        )
        return super().validate(attrs)

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_uploaded_by_name(self, obj):
        if obj.uploaded_by:
            return obj.uploaded_by.full_name
        return None

    def get_approved_by_name(self, obj):
        if obj.approved_by:
            return obj.approved_by.full_name
        return None


class StudentPhotoUploadSerializer(serializers.ModelSerializer):
    """Serializer for uploading student photos"""
    class Meta:
        from .models import StudentPhoto
        model = StudentPhoto
        fields = ['student', 'academic_year', 'image']

    def validate(self, attrs):
        _check_refs(
            self,
            student=(attrs.get('student'), 'organization_id'),
            academic_year=(attrs.get('academic_year'), 'organization_id'),
        )
        return super().validate(attrs)

    def create(self, validated_data):
        from .models import StudentPhoto
        from PIL import Image
        import os

        # Set uploaded_by from request context
        request = self.context.get('request')
        user_profile = None
        is_admin = False

        if request and hasattr(request, 'user') and request.user.is_authenticated:
            if hasattr(request.user, 'profile'):
                user_profile = request.user.profile
                validated_data['uploaded_by'] = user_profile
                # Check if user is admin (super_admin or school_admin)
                is_admin = user_profile.role in ['super_admin', 'school_admin']
            # Also check if user is superuser
            if request.user.is_superuser:
                is_admin = True

        # Auto-approve photos uploaded by admin users
        if is_admin:
            validated_data['status'] = 'approved'
            validated_data['is_current'] = True
            validated_data['approved_by'] = user_profile
            # Clear is_current flag on existing photos for this student
            student = validated_data.get('student')
            if student:
                StudentPhoto.objects.filter(
                    student=student,
                    is_current=True
                ).update(is_current=False)
        else:
            # Non-admin uploads require approval
            validated_data['status'] = 'pending'
            validated_data['is_current'] = False

        photo = StudentPhoto.objects.create(**validated_data)

        # Extract image metadata
        try:
            img = Image.open(photo.image.path)
            photo.width = img.width
            photo.height = img.height
            photo.file_size = os.path.getsize(photo.image.path)
            photo.save(update_fields=['width', 'height', 'file_size'])
        except Exception:
            # If metadata extraction fails, continue without it
            pass

        return photo
# =============================================================================
# ADDITIONAL PHASE B SERIALIZERS
# These should be appended to academics/serializers.py
# =============================================================================

# StudentEnrollmentListSerializer - minimal fields for list
class StudentEnrollmentListSerializer(serializers.ModelSerializer):
    """Minimal serializer for listing student enrollments"""
    student_name = serializers.SerializerMethodField()
    student_admission_number = serializers.CharField(
        source='student.admission_number',
        read_only=True
    )
    section_name = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(
        source='academic_year.name',
        read_only=True
    )
    status_display = serializers.CharField(
        source='get_status_display',
        read_only=True
    )

    class Meta:
        from .models import StudentEnrollment
        model = StudentEnrollment
        fields = [
            'id', 'student', 'student_name', 'student_admission_number',
            'section', 'section_name', 'academic_year', 'academic_year_name',
            'roll_number', 'enrolled_date', 'exit_date',
            'status', 'status_display', 'is_current'
        ]

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_section_name(self, obj):
        return obj.section.full_name


# StudentEnrollmentDetailSerializer - full details with nested student/section info
class StudentEnrollmentDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for student enrollment with nested information"""
    student_info = serializers.SerializerMethodField()
    section_info = serializers.SerializerMethodField()
    academic_year_info = serializers.SerializerMethodField()
    status_display = serializers.CharField(
        source='get_status_display',
        read_only=True
    )
    enrolled_by_name = serializers.SerializerMethodField()

    class Meta:
        from .models import StudentEnrollment
        model = StudentEnrollment
        fields = [
            'id', 'student', 'student_info', 'section', 'section_info',
            'academic_year', 'academic_year_info', 'roll_number',
            'enrolled_date', 'exit_date', 'status', 'status_display',
            'is_current', 'enrolled_by', 'enrolled_by_name', 'notes',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'enrolled_by', 'created_at', 'updated_at']

    def get_student_info(self, obj):
        """Return nested student information"""
        return {
            'id': str(obj.student.id),
            'admission_number': obj.student.admission_number,
            'first_name': obj.student.first_name,
            'last_name': obj.student.last_name,
            'full_name': f"{obj.student.first_name} {obj.student.last_name}",
            'status': obj.student.status,
        }

    def get_section_info(self, obj):
        """Return nested section information"""
        return {
            'id': str(obj.section.id),
            'name': obj.section.name,
            'full_name': obj.section.full_name,
            'grade_number': obj.section.grade.number,
            'grade_name': obj.section.grade.name,
            'capacity': obj.section.capacity,
            'current_strength': obj.section.current_strength,
        }

    def get_academic_year_info(self, obj):
        """Return nested academic year information"""
        return {
            'id': str(obj.academic_year.id),
            'name': obj.academic_year.name,
            'start_date': obj.academic_year.start_date,
            'end_date': obj.academic_year.end_date,
            'status': obj.academic_year.status,
            'is_current': obj.academic_year.is_current,
        }

    def get_enrolled_by_name(self, obj):
        """Return enrolled_by user's full name"""
        if obj.enrolled_by:
            return obj.enrolled_by.full_name
        return None


# Enhanced StudentEnrollmentCreateSerializer - for enrolling students with validation
class StudentEnrollmentCreateSerializerEnhanced(serializers.ModelSerializer):
    """Serializer for creating student enrollments with comprehensive validation"""

    class Meta:
        from .models import StudentEnrollment
        model = StudentEnrollment
        fields = [
            'student', 'grade', 'section', 'academic_year',
            'roll_number', 'enrolled_date', 'notes'
        ]
        extra_kwargs = {
            'section': {'required': False, 'allow_null': True},
        }

    def validate(self, data):
        """Validate student enrollment - check for duplicates and capacity"""
        from .models import StudentEnrollment

        student = data.get('student')
        grade = data.get('grade')
        section = data.get('section')
        academic_year = data.get('academic_year')

        # Auto-fill grade from section if not provided
        if not grade and section:
            data['grade'] = section.grade
            grade = section.grade
        elif not grade and not section:
            raise serializers.ValidationError(
                {"grade": "Either grade or section must be provided."}
            )

        # Validate section belongs to grade
        if section and grade and section.grade_id != grade.id:
            raise serializers.ValidationError(
                {"section": "Section does not belong to the specified grade."}
            )

        # Check if student is already enrolled in the same academic year
        existing_enrollment = StudentEnrollment.objects.filter(
            student=student,
            academic_year=academic_year,
            is_current=True
        ).exclude(
            pk=self.instance.pk if self.instance else None
        )

        if existing_enrollment.exists():
            enrollment = existing_enrollment.first()
            location = enrollment.section.full_name if enrollment.section else enrollment.grade.name
            raise serializers.ValidationError({
                'student': f"Student is already enrolled in {location} "
                          f"for academic year {academic_year.name}"
            })

        # Check capacity only if section is provided
        if section:
            if section.capacity is not None and section.current_strength >= section.capacity:
                raise serializers.ValidationError({
                    'section': f"Section {section.full_name} is at full capacity "
                              f"({section.current_strength}/{section.capacity})"
                })

            # Validate academic year matches section's academic year
            if section.academic_year != academic_year:
                raise serializers.ValidationError({
                    'academic_year': f"Academic year must match section's academic year "
                                    f"({section.academic_year.name})"
                })

        return data

    def create(self, validated_data):
        """Create enrollment and update student's current section"""
        from .models import StudentEnrollment

        # Set enrolled_by from request context
        request = self.context.get('request')
        if request and hasattr(request, 'user'):
            try:
                validated_data['enrolled_by'] = request.user.profile
            except Exception:
                pass

        # Set is_current to True for new enrollments
        validated_data['is_current'] = True

        enrollment = StudentEnrollment.objects.create(**validated_data)

        # Update student's current section and academic year (only if section assigned)
        student = enrollment.student
        if enrollment.section:
            student.current_section = enrollment.section
        student.academic_year = enrollment.academic_year
        if enrollment.roll_number:
            student.roll_number = enrollment.roll_number
        student.save()

        return enrollment


# StudentPhotoListSerializer - for photo gallery view
class StudentPhotoListSerializerEnhanced(serializers.ModelSerializer):
    """Minimal serializer for student photo gallery view"""
    student_name = serializers.SerializerMethodField()
    student_admission_number = serializers.CharField(
        source='student.admission_number',
        read_only=True
    )
    status_display = serializers.CharField(
        source='get_status_display',
        read_only=True
    )
    uploaded_by_name = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(
        source='academic_year.name',
        read_only=True
    )
    image_url = serializers.SerializerMethodField()

    class Meta:
        from .models import StudentPhoto
        model = StudentPhoto
        fields = [
            'id', 'student', 'student_name', 'student_admission_number',
            'image', 'image_url', 'status', 'status_display',
            'is_current', 'uploaded_by', 'uploaded_by_name',
            'uploaded_at', 'academic_year', 'academic_year_name',
            'width', 'height', 'file_size'
        ]

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_uploaded_by_name(self, obj):
        if obj.uploaded_by:
            return obj.uploaded_by.full_name
        return None

    def get_image_url(self, obj):
        if obj.image:
            request = self.context.get('request')
            if request:
                return sign_file_url(request, obj.image)
            return sign_file_url(None, obj.image)
        return None


# StudentPhotoDetailSerializer - full details
class StudentPhotoDetailSerializerEnhanced(serializers.ModelSerializer):
    """Detailed serializer for student photo with full information"""
    student_info = serializers.SerializerMethodField()
    status_display = serializers.CharField(
        source='get_status_display',
        read_only=True
    )
    uploaded_by_info = serializers.SerializerMethodField()
    approved_by_info = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(
        source='academic_year.name',
        read_only=True
    )
    image_url = serializers.SerializerMethodField()

    class Meta:
        from .models import StudentPhoto
        model = StudentPhoto
        fields = [
            'id', 'student', 'student_info', 'image', 'image_url',
            'status', 'status_display', 'uploaded_by', 'uploaded_by_info',
            'uploaded_at', 'approved_by', 'approved_by_info', 'approved_at',
            'rejection_reason', 'is_current', 'file_size', 'width', 'height',
            'academic_year', 'academic_year_name', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'uploaded_by', 'uploaded_at', 'approved_by',
            'approved_at', 'created_at', 'updated_at'
        ]

    def get_student_info(self, obj):
        """Return nested student information"""
        section_name = None
        if obj.student.current_section:
            section_name = obj.student.current_section.full_name

        return {
            'id': str(obj.student.id),
            'admission_number': obj.student.admission_number,
            'first_name': obj.student.first_name,
            'last_name': obj.student.last_name,
            'full_name': f"{obj.student.first_name} {obj.student.last_name}",
            'current_section': section_name,
        }

    def get_uploaded_by_info(self, obj):
        """Return nested uploader information"""
        if not obj.uploaded_by:
            return None
        return {
            'id': str(obj.uploaded_by.id),
            'full_name': obj.uploaded_by.full_name,
            'role': obj.uploaded_by.role,
        }

    def get_approved_by_info(self, obj):
        """Return nested approver information"""
        if not obj.approved_by:
            return None
        return {
            'id': str(obj.approved_by.id),
            'full_name': obj.approved_by.full_name,
            'role': obj.approved_by.role,
        }

    def get_image_url(self, obj):
        if obj.image:
            request = self.context.get('request')
            if request:
                return sign_file_url(request, obj.image)
            return sign_file_url(None, obj.image)
        return None


# StudentPhotoUploadSerializer - for uploading new photos with validation
class StudentPhotoUploadSerializerEnhanced(serializers.ModelSerializer):
    """Serializer for uploading new student photos with validation"""

    class Meta:
        from .models import StudentPhoto
        model = StudentPhoto
        fields = [
            'student', 'image', 'academic_year'
        ]

    def validate_image(self, value):
        """Validate image file size and format"""
        # Maximum file size: 5MB
        max_size = 5 * 1024 * 1024  # 5MB in bytes

        if value.size > max_size:
            raise serializers.ValidationError(
                f"Image file size ({value.size / (1024*1024):.2f}MB) exceeds "
                f"maximum allowed size (5MB). Please compress the image."
            )

        # Validate image format
        allowed_formats = ['image/jpeg', 'image/jpg', 'image/png']
        content_type = value.content_type

        if content_type not in allowed_formats:
            raise serializers.ValidationError(
                f"Invalid image format '{content_type}'. "
                f"Allowed formats: JPEG, PNG"
            )

        return value

    def create(self, validated_data):
        """Create student photo with metadata"""
        from PIL import Image
        import os
        from .models import StudentPhoto

        request = self.context.get('request')
        uploaded_by = None
        if request and hasattr(request, 'user'):
            try:
                uploaded_by = request.user.profile
            except Exception:
                pass

        # Create photo instance
        photo = StudentPhoto.objects.create(
            student=validated_data['student'],
            image=validated_data['image'],
            academic_year=validated_data.get('academic_year'),
            uploaded_by=uploaded_by,
            status='pending',  # Default to pending approval
            is_current=False,
        )

        # Extract image metadata
        try:
            img = Image.open(photo.image.path)
            photo.width = img.width
            photo.height = img.height
            photo.file_size = os.path.getsize(photo.image.path)
            photo.save(update_fields=['width', 'height', 'file_size'])
        except Exception:
            # If metadata extraction fails, just continue
            pass

        return photo


# StudentPhotoApprovalSerializer - for admin approval/rejection
class StudentPhotoApprovalSerializer(serializers.Serializer):
    """Serializer for admin approval/rejection of student photos"""
    status = serializers.ChoiceField(
        choices=['approved', 'rejected'],
        help_text="Approve or reject the photo"
    )
    rejection_reason = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="Required if rejecting the photo"
    )
    set_as_current = serializers.BooleanField(
        default=True,
        help_text="Set as current photo if approved"
    )

    def validate(self, data):
        """Validate rejection reason is provided when rejecting"""
        status = data.get('status')
        rejection_reason = data.get('rejection_reason', '').strip()

        if status == 'rejected' and not rejection_reason:
            raise serializers.ValidationError({
                'rejection_reason': 'Rejection reason is required when rejecting a photo'
            })

        if status == 'approved' and rejection_reason:
            raise serializers.ValidationError({
                'rejection_reason': 'Rejection reason should not be provided when approving'
            })

        return data

    def update(self, instance, validated_data):
        """Update photo approval status"""
        from django.utils import timezone

        status = validated_data.get('status')
        set_as_current = validated_data.get('set_as_current', True)

        # Set approval fields
        instance.status = status
        instance.rejection_reason = validated_data.get('rejection_reason', '')

        # Set approved_by and approved_at
        request = self.context.get('request')
        if request and hasattr(request, 'user'):
            try:
                instance.approved_by = request.user.profile
            except Exception:
                pass

        instance.approved_at = timezone.now()

        # If approved and set_as_current, make it the current photo
        if status == 'approved' and set_as_current:
            instance.is_current = True

        instance.save()

        return instance


# Enhanced StudentSerializer - update existing with Phase B features
class StudentSerializerEnhanced(serializers.ModelSerializer):
    """
    Enhanced Student serializer with Phase B features:
    - current_section_info (nested)
    - current_photo (nested, only approved & is_current)
    - enrollment_history (list of past enrollments)
    - computed fields (has_current_photo, photo_pending_approval)
    - status with display label
    """
    current_section_info = serializers.SerializerMethodField()
    current_photo = serializers.SerializerMethodField()
    enrollment_history = serializers.SerializerMethodField()
    status_display = serializers.CharField(
        source='get_status_display',
        read_only=True
    )
    full_name = serializers.SerializerMethodField()
    has_current_photo = serializers.SerializerMethodField()
    photo_pending_approval = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(
        source='academic_year.name',
        read_only=True
    )

    class Meta:
        model = Student
        fields = [
            'id', 'admission_number', 'roll_number', 'first_name', 'last_name',
            'full_name', 'date_of_birth', 'gender', 'email', 'phone',
            'current_section', 'current_section_info', 'academic_year',
            'academic_year_name', 'address_line1', 'address_line2',
            'city', 'state', 'country', 'postal_code', 'admission_date',
            'blood_group', 'status', 'status_display', 'current_photo',
            'has_current_photo', 'photo_pending_approval', 'enrollment_history',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}"

    def get_has_current_photo(self, obj):
        """Check if student has an approved current photo"""
        return obj.photos.filter(is_current=True, status='approved').exists()

    def get_photo_pending_approval(self, obj):
        """Check if student has a photo pending approval"""
        return obj.photos.filter(status='pending').exists()

    def get_current_section_info(self, obj):
        """Return nested current section information"""
        if not obj.current_section:
            return None

        class_teacher_name = None
        if obj.current_section.class_teacher:
            class_teacher_name = obj.current_section.class_teacher.full_name

        return {
            'id': str(obj.current_section.id),
            'name': obj.current_section.name,
            'full_name': obj.current_section.full_name,
            'grade_number': obj.current_section.grade.number,
            'grade_name': obj.current_section.grade.name,
            'class_teacher': class_teacher_name,
        }

    def get_current_photo(self, obj):
        """Return current approved photo information (nested, only approved & is_current)"""
        from .models import StudentPhoto

        photo = obj.photos.filter(is_current=True, status='approved').first()
        if not photo:
            return None

        request = self.context.get('request')
        image_url = None
        if photo.image:
            if request:
                image_url = sign_file_url(request, photo.image)
            else:
                image_url = sign_file_url(None, photo.image)

        return {
            'id': str(photo.id),
            'image_url': image_url,
            'uploaded_at': photo.uploaded_at,
            'academic_year': photo.academic_year.name if photo.academic_year else None,
            'width': photo.width,
            'height': photo.height,
        }

    def get_enrollment_history(self, obj):
        """Return list of past enrollments"""
        from .models import StudentEnrollment

        # Get all non-current enrollments
        enrollments = obj.enrollments.filter(
            is_current=False
        ).order_by('-academic_year__start_date')[:5]  # Last 5 enrollments

        return [{
            'id': str(enrollment.id),
            'section': enrollment.section.full_name,
            'academic_year': enrollment.academic_year.name,
            'roll_number': enrollment.roll_number,
            'enrolled_date': enrollment.enrolled_date,
            'exit_date': enrollment.exit_date,
            'status': enrollment.get_status_display(),
        } for enrollment in enrollments]


# =============================================================================
# PHASE C: TEACHER ASSIGNMENT SERIALIZERS
# =============================================================================

class ClassTeacherListSerializer(serializers.ModelSerializer):
    """Minimal serializer for listing class teacher assignments"""
    section_info = serializers.SerializerMethodField()
    teacher_info = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(
        source='academic_year.name',
        read_only=True
    )

    class Meta:
        model = ClassTeacher
        fields = [
            'id', 'section', 'section_info', 'teacher', 'teacher_info',
            'academic_year', 'academic_year_name', 'is_primary', 'assigned_at'
        ]

    def get_section_info(self, obj):
        """Return nested section information with grade"""
        return {
            'id': str(obj.section.id),
            'name': obj.section.name,
            'full_name': obj.section.full_name,
            'grade_number': obj.section.grade.number,
            'grade_name': obj.section.grade.name,
        }

    def get_teacher_info(self, obj):
        """Return nested teacher information"""
        return {
            'id': str(obj.teacher.id),
            'full_name': obj.teacher.full_name,
            'email': obj.teacher.user.email if obj.teacher.user else None,
        }


class ClassTeacherDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for class teacher assignment with full information"""
    section_info = serializers.SerializerMethodField()
    teacher_info = serializers.SerializerMethodField()
    academic_year_info = serializers.SerializerMethodField()
    assigned_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ClassTeacher
        fields = [
            'id', 'section', 'section_info', 'teacher', 'teacher_info',
            'academic_year', 'academic_year_info', 'is_primary',
            'assigned_by', 'assigned_by_name', 'assigned_at',
            'notes', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'assigned_by', 'assigned_at', 'created_at', 'updated_at']

    def get_section_info(self, obj):
        """Return nested section information with grade"""
        return {
            'id': str(obj.section.id),
            'name': obj.section.name,
            'full_name': obj.section.full_name,
            'grade_number': obj.section.grade.number,
            'grade_name': obj.section.grade.name,
            'capacity': obj.section.capacity,
            'current_strength': obj.section.current_strength,
        }

    def get_teacher_info(self, obj):
        """Return nested teacher information"""
        return {
            'id': str(obj.teacher.id),
            'full_name': obj.teacher.full_name,
            'email': obj.teacher.user.email if obj.teacher.user else None,
            'phone': obj.teacher.phone,
            'role': obj.teacher.role,
        }

    def get_academic_year_info(self, obj):
        """Return nested academic year information"""
        return {
            'id': str(obj.academic_year.id),
            'name': obj.academic_year.name,
            'start_date': obj.academic_year.start_date,
            'end_date': obj.academic_year.end_date,
            'is_current': obj.academic_year.is_current,
        }

    def get_assigned_by_name(self, obj):
        """Return assigned_by user's full name"""
        if obj.assigned_by:
            return obj.assigned_by.full_name
        return None


class ClassTeacherCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating class teacher assignments with validation"""

    class Meta:
        model = ClassTeacher
        fields = [
            'section', 'teacher', 'academic_year', 'is_primary', 'notes'
        ]

    def validate(self, data):
        """
        Validate class teacher assignment:
        - Check if primary class teacher already exists for section+year
        - Ensure teacher is not already assigned as primary to another section
        """
        # PATCH sends only the changed fields: fall back to the stored values
        current = self.instance
        section = data.get('section', getattr(current, 'section', None))
        teacher = data.get('teacher', getattr(current, 'teacher', None))
        academic_year = data.get('academic_year', getattr(current, 'academic_year', None))
        is_primary = data.get('is_primary', current.is_primary if current else True)

        _check_refs(
            self,
            section=(section, 'academic_year.organization_id'),
            teacher=(teacher, 'organization_id'),
            academic_year=(academic_year, 'organization_id'),
        )

        # The same teacher can't be assigned to one section twice
        if teacher is not None and ClassTeacher.objects.filter(
            section=section, academic_year=academic_year, teacher=teacher
        ).exclude(pk=current.pk if current else None).exists():
            raise serializers.ValidationError({'teacher': 'This teacher is already assigned to this section.'})

        # Check if primary class teacher already exists for this section+year
        if is_primary:
            existing_primary = ClassTeacher.objects.filter(
                section=section,
                academic_year=academic_year,
                is_primary=True
            ).exclude(
                pk=self.instance.pk if self.instance else None
            )

            if existing_primary.exists():
                primary_teacher = existing_primary.first()
                raise serializers.ValidationError({
                    'is_primary': f"Primary class teacher already exists for this section "
                                  f"({primary_teacher.teacher.full_name}). "
                                  f"Please mark the existing assignment as non-primary first."
                })

            # Check if teacher is already a primary class teacher for another section
            teacher_primary_assignments = ClassTeacher.objects.filter(
                teacher=teacher,
                academic_year=academic_year,
                is_primary=True
            ).exclude(
                pk=self.instance.pk if self.instance else None
            )

            if teacher_primary_assignments.exists():
                assignment = teacher_primary_assignments.first()
                raise serializers.ValidationError({
                    'teacher': f"This teacher is already the primary class teacher for "
                              f"{assignment.section.full_name}. A teacher can only be the "
                              f"primary class teacher for one section per academic year."
                })

        # Validate academic year matches section's academic year
        if section.academic_year != academic_year:
            raise serializers.ValidationError({
                'academic_year': f"Academic year must match section's academic year "
                                f"({section.academic_year.name})"
            })

        return data

    def create(self, validated_data):
        """Create class teacher assignment and set assigned_by from request"""
        from django.utils import timezone

        # Set assigned_by from request context
        request = self.context.get('request')
        if request and hasattr(request, 'user'):
            try:
                validated_data['assigned_by'] = request.user.profile
            except Exception:
                pass

        # Set assigned_at timestamp
        validated_data['assigned_at'] = timezone.now()

        return super().create(validated_data)


class SubjectTeacherListSerializer(serializers.ModelSerializer):
    """Minimal serializer for listing subject teacher assignments"""
    section_info = serializers.SerializerMethodField()
    subject_info = serializers.SerializerMethodField()
    teacher_info = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(
        source='academic_year.name',
        read_only=True
    )

    class Meta:
        model = SubjectTeacher
        fields = [
            'id', 'section', 'section_info', 'subject', 'subject_info',
            'teacher', 'teacher_info', 'academic_year', 'academic_year_name',
            'periods_per_week', 'is_active'
        ]

    def get_section_info(self, obj):
        """Return nested section information"""
        return {
            'id': str(obj.section.id),
            'name': obj.section.name,
            'full_name': obj.section.full_name,
            'grade_number': obj.section.grade.number,
        }

    def get_subject_info(self, obj):
        """Return nested subject information"""
        return {
            'id': str(obj.subject.id),
            'name': obj.subject.name,
            'code': obj.subject.code,
        }

    def get_teacher_info(self, obj):
        """Return nested teacher information"""
        return {
            'id': str(obj.teacher.id),
            'full_name': obj.teacher.full_name,
            'email': obj.teacher.user.email if obj.teacher.user else None,
        }


class SubjectTeacherDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for subject teacher assignment with full information"""
    section_info = serializers.SerializerMethodField()
    subject_info = serializers.SerializerMethodField()
    teacher_info = serializers.SerializerMethodField()
    academic_year_info = serializers.SerializerMethodField()
    assigned_by_name = serializers.SerializerMethodField()

    class Meta:
        model = SubjectTeacher
        fields = [
            'id', 'section', 'section_info', 'subject', 'subject_info',
            'teacher', 'teacher_info', 'academic_year', 'academic_year_info',
            'periods_per_week', 'is_active', 'assigned_by', 'assigned_by_name',
            'assigned_at', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'assigned_by', 'assigned_at', 'created_at', 'updated_at']

    def get_section_info(self, obj):
        """Return nested section information"""
        return {
            'id': str(obj.section.id),
            'name': obj.section.name,
            'full_name': obj.section.full_name,
            'grade_number': obj.section.grade.number,
            'grade_name': obj.section.grade.name,
        }

    def get_subject_info(self, obj):
        """Return nested subject information"""
        return {
            'id': str(obj.subject.id),
            'name': obj.subject.name,
            'code': obj.subject.code,
            'description': obj.subject.description,
        }

    def get_teacher_info(self, obj):
        """Return nested teacher information"""
        return {
            'id': str(obj.teacher.id),
            'full_name': obj.teacher.full_name,
            'email': obj.teacher.user.email if obj.teacher.user else None,
            'phone': obj.teacher.phone,
            'role': obj.teacher.role,
        }

    def get_academic_year_info(self, obj):
        """Return nested academic year information"""
        return {
            'id': str(obj.academic_year.id),
            'name': obj.academic_year.name,
            'start_date': obj.academic_year.start_date,
            'end_date': obj.academic_year.end_date,
            'is_current': obj.academic_year.is_current,
        }

    def get_assigned_by_name(self, obj):
        """Return assigned_by user's full name"""
        if obj.assigned_by:
            return obj.assigned_by.full_name
        return None


class SubjectTeacherCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating subject teacher assignments with validation"""

    class Meta:
        model = SubjectTeacher
        fields = [
            'section', 'subject', 'teacher', 'academic_year',
            'periods_per_week'
        ]

    def validate(self, data):
        """
        Validate subject teacher assignment:
        - Check unique constraint (section+subject+academic_year)
        - Ensure academic year matches section's academic year
        - Validate periods_per_week is reasonable
        """
        current = self.instance
        section = data.get('section', getattr(current, 'section', None))
        subject = data.get('subject', getattr(current, 'subject', None))
        academic_year = data.get('academic_year', getattr(current, 'academic_year', None))
        periods_per_week = data.get('periods_per_week')

        _check_refs(
            self,
            section=(section, 'academic_year.organization_id'),
            subject=(subject, 'organization_id'),
            teacher=(data.get('teacher'), 'organization_id'),
            academic_year=(academic_year, 'organization_id'),
        )

        # Check unique constraint
        existing_assignment = SubjectTeacher.objects.filter(
            section=section,
            subject=subject,
            academic_year=academic_year
        ).exclude(
            pk=self.instance.pk if self.instance else None
        )

        if existing_assignment.exists():
            teacher = existing_assignment.first().teacher
            raise serializers.ValidationError({
                'subject': f"Subject {subject.name} is already assigned to "
                          f"{teacher.full_name} for this section in {academic_year.name}. "
                          f"Please update the existing assignment instead."
            })

        # Validate academic year matches section's academic year
        if section.academic_year != academic_year:
            raise serializers.ValidationError({
                'academic_year': f"Academic year must match section's academic year "
                                f"({section.academic_year.name})"
            })

        # Validate periods_per_week is reasonable (1-10)
        if periods_per_week is not None:
            if periods_per_week < 1:
                raise serializers.ValidationError({
                    'periods_per_week': 'Periods per week must be at least 1'
                })
            if periods_per_week > 10:
                raise serializers.ValidationError({
                    'periods_per_week': 'Periods per week cannot exceed 10. '
                                       'Please verify this value is correct.'
                })

        return data

    def create(self, validated_data):
        """Create subject teacher assignment and set assigned_by from request"""
        from django.utils import timezone

        # Set assigned_by from request context
        request = self.context.get('request')
        if request and hasattr(request, 'user'):
            try:
                validated_data['assigned_by'] = request.user.profile
            except Exception:
                pass

        # Set assigned_at timestamp
        validated_data['assigned_at'] = timezone.now()

        # Default is_active to True
        if 'is_active' not in validated_data:
            validated_data['is_active'] = True

        return super().create(validated_data)


class SectionTeachersSerializer(serializers.Serializer):
    """
    Serializer for viewing all teachers assigned to a section.
    Used in section detail view to show:
    - Primary class teacher
    - Assistant class teachers
    - All subject teachers
    """
    section_id = serializers.UUIDField()
    section_name = serializers.CharField()
    academic_year_name = serializers.CharField()

    class_teacher = serializers.SerializerMethodField()
    assistant_teachers = serializers.SerializerMethodField()
    subject_teachers = serializers.SerializerMethodField()

    def get_class_teacher(self, obj):
        """Get primary class teacher"""
        section = obj.get('section')
        if not section:
            return None

        primary_assignment = ClassTeacher.objects.filter(
            section=section,
            is_primary=True,
            academic_year=section.academic_year
        ).select_related('teacher', 'teacher__user').first()

        if not primary_assignment:
            return None

        return {
            'id': str(primary_assignment.id),
            'teacher_id': str(primary_assignment.teacher.id),
            'teacher_name': primary_assignment.teacher.full_name,
            'teacher_email': primary_assignment.teacher.user.email if primary_assignment.teacher.user else None,
            'assigned_at': primary_assignment.assigned_at,
        }

    def get_assistant_teachers(self, obj):
        """Get assistant class teachers (non-primary)"""
        section = obj.get('section')
        if not section:
            return []

        assistant_assignments = ClassTeacher.objects.filter(
            section=section,
            is_primary=False,
            academic_year=section.academic_year
        ).select_related('teacher', 'teacher__user')

        return [{
            'id': str(assignment.id),
            'teacher_id': str(assignment.teacher.id),
            'teacher_name': assignment.teacher.full_name,
            'teacher_email': assignment.teacher.user.email if assignment.teacher.user else None,
            'assigned_at': assignment.assigned_at,
        } for assignment in assistant_assignments]

    def get_subject_teachers(self, obj):
        """Get all subject teachers for this section"""
        section = obj.get('section')
        if not section:
            return []

        subject_assignments = SubjectTeacher.objects.filter(
            section=section,
            academic_year=section.academic_year,
            is_active=True
        ).select_related('teacher', 'teacher__user', 'subject').order_by('subject__name')

        return [{
            'id': str(assignment.id),
            'subject_id': str(assignment.subject.id),
            'subject_name': assignment.subject.name,
            'subject_code': assignment.subject.code,
            'teacher_id': str(assignment.teacher.id),
            'teacher_name': assignment.teacher.full_name,
            'teacher_email': assignment.teacher.user.email if assignment.teacher.user else None,
            'periods_per_week': assignment.periods_per_week,
        } for assignment in subject_assignments]


# =============================================================================
# ROOM LAYOUT & SEATING ARRANGEMENT SERIALIZERS
# =============================================================================

class DeskSerializer(serializers.ModelSerializer):
    """Serializer for individual desks in a room layout."""
    class Meta:
        model = Desk
        fields = ['id', 'room_layout', 'row', 'column', 'capacity', 'is_active', 'label']
        read_only_fields = ['id']


class RoomLayoutListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing room layouts."""
    total_seats = serializers.SerializerMethodField()
    desk_count = serializers.SerializerMethodField()
    sections_count = serializers.SerializerMethodField()

    class Meta:
        model = RoomLayout
        fields = [
            'id', 'name', 'rows', 'columns', 'total_seats', 'desk_count',
            'sections_count', 'description', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_total_seats(self, obj):
        return obj.total_seats

    def get_desk_count(self, obj):
        return obj.desk_count

    def get_sections_count(self, obj):
        return obj.sections.count()


class RoomLayoutDetailSerializer(serializers.ModelSerializer):
    """Detail serializer for room layout with nested desks (read + write)."""
    desks = DeskSerializer(many=True, read_only=True)
    total_seats = serializers.SerializerMethodField()
    desk_count = serializers.SerializerMethodField()
    sections_count = serializers.SerializerMethodField()

    # Write-only field for creating/updating desks
    desks_data = serializers.ListField(
        child=serializers.DictField(),
        write_only=True,
        required=False,
        help_text="Array of desk definitions: [{row, column, capacity, is_active}]"
    )

    class Meta:
        model = RoomLayout
        fields = [
            'id', 'name', 'rows', 'columns', 'total_seats', 'desk_count',
            'sections_count', 'description', 'is_active',
            'desks', 'desks_data',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_total_seats(self, obj):
        return obj.total_seats

    def get_desk_count(self, obj):
        return obj.desk_count

    def get_sections_count(self, obj):
        return obj.sections.count()

    def validate(self, data):
        desks_data = data.get('desks_data')
        if desks_data is not None:
            rows = data.get('rows', getattr(self.instance, 'rows', None))
            columns = data.get('columns', getattr(self.instance, 'columns', None))
            seen = set()
            for desk in desks_data:
                try:
                    row, column = int(desk['row']), int(desk['column'])
                    capacity = int(desk.get('capacity', 2))
                except (KeyError, TypeError, ValueError):
                    raise serializers.ValidationError(
                        {'desks_data': 'Each desk needs integer row and column (and capacity 1-3).'})
                if not 1 <= capacity <= 3:
                    raise serializers.ValidationError({'desks_data': 'Desk capacity must be between 1 and 3.'})
                if row < 0 or column < 0 or (rows is not None and row >= rows) or (
                        columns is not None and column >= columns):
                    raise serializers.ValidationError({'desks_data': 'Desk position is outside the room grid.'})
                if (row, column) in seen:
                    raise serializers.ValidationError({'desks_data': 'Duplicate desk position.'})
                seen.add((row, column))
        return data

    def _create_desks(self, room_layout, desks_data):
        """Create desks from data array."""
        desks = []
        for desk_data in desks_data:
            desks.append(Desk(
                room_layout=room_layout,
                row=desk_data['row'],
                column=desk_data['column'],
                capacity=desk_data.get('capacity', 2),
                is_active=desk_data.get('is_active', True),
                label=desk_data.get('label', ''),
            ))
        Desk.objects.bulk_create(desks)

    @transaction.atomic
    def create(self, validated_data):
        desks_data = validated_data.pop('desks_data', None)
        room_layout = RoomLayout.objects.create(**validated_data)

        if desks_data:
            self._create_desks(room_layout, desks_data)
        else:
            # Auto-generate grid of desks with default capacity
            desks = []
            for r in range(room_layout.rows):
                for c in range(room_layout.columns):
                    desks.append(Desk(
                        room_layout=room_layout,
                        row=r, column=c,
                        capacity=2, is_active=True,
                    ))
            Desk.objects.bulk_create(desks)

        return room_layout

    @transaction.atomic
    def update(self, instance, validated_data):
        desks_data = validated_data.pop('desks_data', None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if desks_data is not None:
            # Replace all desks — clear seating assignments for affected sections first
            SeatingAssignment.objects.filter(
                desk__room_layout=instance
            ).delete()
            instance.desks.all().delete()
            self._create_desks(instance, desks_data)

        return instance


class SeatingAssignmentSerializer(serializers.ModelSerializer):
    """Serializer for seating assignments with nested read-only info."""
    student_info = serializers.SerializerMethodField()
    desk_info = serializers.SerializerMethodField()

    class Meta:
        model = SeatingAssignment
        fields = [
            'id', 'section', 'desk', 'student', 'position',
            'student_info', 'desk_info',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_student_info(self, obj):
        photo_url = None
        photo = obj.student.photos.filter(is_current=True, status='approved').first()
        if photo and photo.image:
            request = self.context.get('request')
            if request:
                photo_url = sign_file_url(request, photo.image)
            else:
                photo_url = sign_file_url(None, photo.image)
        return {
            'id': str(obj.student.id),
            'first_name': obj.student.first_name,
            'last_name': obj.student.last_name,
            'roll_number': obj.student.roll_number,
            'admission_number': obj.student.admission_number,
            'gender': obj.student.gender,
            'photo_url': photo_url,
        }

    def get_desk_info(self, obj):
        return {
            'id': str(obj.desk.id),
            'row': obj.desk.row,
            'column': obj.desk.column,
            'capacity': obj.desk.capacity,
            'label': obj.desk.label,
        }


class SectionSeatingSerializer(serializers.Serializer):
    """Combined response for section seating view."""
    section = SectionSerializer()
    room_layout = RoomLayoutDetailSerializer()
    seating_assignments = SeatingAssignmentSerializer(many=True)
    unassigned_students = serializers.ListField(child=serializers.DictField())


# =============================================================================
# STUDENT DASHBOARD SERIALIZERS (BMAD UX Spec - Student Self-Service)
# =============================================================================

class HomeworkSerializer(serializers.ModelSerializer):
    """Serializer for homework assignments."""
    subject_name = serializers.CharField(source='subject.name', read_only=True)
    subject_code = serializers.CharField(source='subject.code', read_only=True)
    teacher_name = serializers.SerializerMethodField()
    section_name = serializers.SerializerMethodField()
    days_until_due = serializers.ReadOnlyField()
    is_overdue = serializers.ReadOnlyField()
    submission_status = serializers.SerializerMethodField()

    class Meta:
        from .models import Homework
        model = Homework
        fields = [
            'id', 'title', 'description', 'subject', 'subject_name', 'subject_code',
            'teacher', 'teacher_name', 'section', 'section_name',
            'assigned_date', 'due_date', 'days_until_due', 'is_overdue',
            'priority', 'attachment', 'submission_status',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_teacher_name(self, obj):
        if obj.teacher:
            return f"{obj.teacher.user.first_name} {obj.teacher.user.last_name}".strip()
        return None

    def get_section_name(self, obj):
        return obj.section.full_name if obj.section else None

    def get_submission_status(self, obj):
        """Get submission status for the current student."""
        request = self.context.get('request')
        if request and hasattr(request.user, 'profile') and hasattr(request.user.profile, 'student_record'):
            student = request.user.profile.student_record
            from .models import HomeworkSubmission
            submission = HomeworkSubmission.objects.filter(homework=obj, student=student).first()
            if submission:
                return {
                    'status': submission.status,
                    'submitted_at': submission.submitted_at,
                    'is_late': submission.is_late
                }
        return None


class HomeworkSubmissionSerializer(serializers.ModelSerializer):
    """Serializer for homework submissions."""
    homework_title = serializers.CharField(source='homework.title', read_only=True)
    homework_subject = serializers.CharField(source='homework.subject.name', read_only=True)
    homework_due_date = serializers.DateField(source='homework.due_date', read_only=True)
    student_name = serializers.SerializerMethodField()
    is_late = serializers.ReadOnlyField()
    graded_by_name = serializers.SerializerMethodField()

    class Meta:
        from .models import HomeworkSubmission
        model = HomeworkSubmission
        fields = [
            'id', 'homework', 'homework_title', 'homework_subject', 'homework_due_date',
            'student', 'student_name', 'status', 'submitted_at', 'is_late',
            'submission_file', 'submission_text',
            'marks_obtained', 'max_marks', 'teacher_feedback',
            'graded_at', 'graded_by', 'graded_by_name',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'is_late', 'graded_at', 'graded_by']

    def get_student_name(self, obj):
        return obj.student.full_name

    def get_graded_by_name(self, obj):
        if obj.graded_by:
            return f"{obj.graded_by.user.first_name} {obj.graded_by.user.last_name}".strip()
        return None


class ResultShareSerializer(serializers.ModelSerializer):
    """Serializer for result sharing (privacy-first results)."""
    exam_type_name = serializers.CharField(source='exam_result.exam_type.name', read_only=True)
    student_name = serializers.CharField(source='student.full_name', read_only=True)
    percentage = serializers.DecimalField(source='exam_result.percentage', max_digits=5, decimal_places=2, read_only=True)
    grade = serializers.CharField(source='exam_result.grade', read_only=True)
    rank = serializers.IntegerField(source='exam_result.rank', read_only=True)
    can_auto_share = serializers.ReadOnlyField()

    class Meta:
        from .models import ResultShare
        model = ResultShare
        fields = [
            'id', 'exam_result', 'exam_type_name', 'student', 'student_name',
            'percentage', 'grade', 'rank',
            'shared_with_parents', 'student_viewed_at', 'shared_at',
            'auto_shared', 'can_auto_share', 'parent_viewed_at',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'can_auto_share', 'auto_shared']


class LeaderboardParticipationSerializer(serializers.ModelSerializer):
    """Serializer for leaderboard opt-in/opt-out."""
    student_name = serializers.CharField(source='student.full_name', read_only=True)
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)

    class Meta:
        from .models import LeaderboardParticipation
        model = LeaderboardParticipation
        fields = [
            'id', 'student', 'student_name', 'academic_year', 'academic_year_name',
            'is_opted_in', 'opted_in_at', 'opted_out_at',
            'display_full_name', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'opted_in_at', 'opted_out_at']


class LeaderboardEntrySerializer(serializers.Serializer):
    """Serializer for individual leaderboard entry."""
    rank = serializers.IntegerField()
    student_name = serializers.CharField()
    display_name = serializers.CharField()
    total_marks = serializers.DecimalField(max_digits=7, decimal_places=2)
    percentage = serializers.DecimalField(max_digits=5, decimal_places=2)
    grade = serializers.CharField()
    is_current_student = serializers.BooleanField(default=False)


class StudentDashboardSerializer(serializers.Serializer):
    """Comprehensive serializer for student dashboard data."""
    # Student basic info
    student_info = serializers.DictField()

    # Today's schedule
    today_schedule = serializers.ListField(child=serializers.DictField())

    # Homework pending
    pending_homework = HomeworkSerializer(many=True)
    homework_due_soon = HomeworkSerializer(many=True)

    # Recent results (private by default)
    recent_results = ResultShareSerializer(many=True)

    # Attendance summary
    attendance_summary = serializers.DictField()

    # Grade summary
    grade_summary = serializers.DictField()

    # Leaderboard (if opted in)
    leaderboard_enabled = serializers.BooleanField()
    leaderboard_data = serializers.ListField(child=LeaderboardEntrySerializer(), required=False)
