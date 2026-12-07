"""A student's own profile: read it, and change only their phone and address.

Students cannot use the staff student endpoints (those are staff-only), so this
is a separate, narrow endpoint that always works on the signed-in student's own
record and only accepts a short list of contact fields.
"""
import re

from rest_framework import serializers, status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

_PHONE = re.compile(r'^[0-9+()\-\s]{6,20}$')


class StudentSelfSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    first_name = serializers.CharField(read_only=True)
    last_name = serializers.CharField(read_only=True)
    email = serializers.CharField(read_only=True)
    admission_number = serializers.CharField(read_only=True)
    roll_number = serializers.CharField(read_only=True)
    gender = serializers.CharField(read_only=True)
    date_of_birth = serializers.DateField(read_only=True)
    blood_group = serializers.CharField(read_only=True)
    admission_date = serializers.DateField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    grade_name = serializers.SerializerMethodField()
    section_name = serializers.SerializerMethodField()
    academic_year_name = serializers.SerializerMethodField()
    phone = serializers.CharField(read_only=True)
    address_line1 = serializers.CharField(read_only=True)
    address_line2 = serializers.CharField(read_only=True)
    city = serializers.CharField(read_only=True)
    state = serializers.CharField(read_only=True)
    postal_code = serializers.CharField(read_only=True)
    guardians = serializers.SerializerMethodField()

    def get_guardians(self, obj):
        from .models_safety import relationship_active_q
        links = obj.studentparent_set.filter(
            relationship_active_q(), parent__deleted_at__isnull=True,
        ).select_related('parent').order_by('-is_primary', 'priority', 'parent__first_name')
        return [
            {
                'name': f'{l.parent.first_name} {l.parent.last_name}'.strip(),
                'relation': l.parent.relation,
                'phone': l.parent.phone,
                'occupation': l.parent.occupation,
                'is_primary': l.is_primary,
            }
            for l in links if l.parent.is_active
        ]

    def get_grade_name(self, obj):
        section = obj.current_section
        return section.grade.name if section and section.grade_id else ''

    def get_section_name(self, obj):
        return obj.current_section.full_name if obj.current_section_id else ''

    def get_academic_year_name(self, obj):
        return obj.academic_year.name if obj.academic_year_id else ''


class StudentSelfUpdateSerializer(serializers.Serializer):
    """The only things a student may change about themselves."""
    phone = serializers.CharField(required=False, allow_blank=True, max_length=20)
    address_line1 = serializers.CharField(required=False, allow_blank=False, max_length=255)
    address_line2 = serializers.CharField(required=False, allow_blank=True, max_length=255)
    city = serializers.CharField(required=False, allow_blank=False, max_length=100)
    state = serializers.CharField(required=False, allow_blank=False, max_length=100)
    postal_code = serializers.CharField(required=False, allow_blank=False, max_length=20)

    def validate_phone(self, value):
        value = value.strip()
        if value and not _PHONE.match(value):
            raise serializers.ValidationError('Enter a valid phone number.')
        return value


class StudentSelfView(APIView):
    permission_classes = [IsAuthenticated]

    def _own_student(self, request):
        profile = getattr(request.user, 'profile', None)
        if profile is None or profile.role != 'student':
            raise PermissionDenied('Only students can use this endpoint.')
        student = getattr(profile, 'student_record', None)
        if student is None:
            raise NotFound('No student record is linked to this account.')
        if student.organization_id != profile.organization_id:
            raise PermissionDenied('This record belongs to another school.')
        return student

    def get(self, request):
        student = self._own_student(request)
        return Response(StudentSelfSerializer(student).data)

    def patch(self, request):
        student = self._own_student(request)
        serializer = StudentSelfUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        for field, value in data.items():
            setattr(student, field, value)
        if data:
            student.save(update_fields=[*data.keys(), 'updated_at'])
        return Response(StudentSelfSerializer(student).data, status=status.HTTP_200_OK)
