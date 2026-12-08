"""
Certificate Serializers

Serializers for certificate templates, requests, certificates, and verification.
"""

from rest_framework import serializers

from tenants.mixins import ensure_same_organization
from .models import (
    CertificateTemplate,
    CertificateRequest,
    Certificate,
    CertificateVerificationLog,
)


# ==============================================================================
# CERTIFICATE TEMPLATE SERIALIZERS
# ==============================================================================

class CertificateTemplateListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing templates"""
    certificate_type_display = serializers.CharField(
        source='get_certificate_type_display',
        read_only=True
    )

    class Meta:
        model = CertificateTemplate
        fields = [
            'id', 'name', 'certificate_type', 'certificate_type_display',
            'is_active', 'validity_days', 'created_at'
        ]


class CertificateTemplateDetailSerializer(serializers.ModelSerializer):
    """Full template serializer with all details"""
    certificate_type_display = serializers.CharField(
        source='get_certificate_type_display',
        read_only=True
    )
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = CertificateTemplate
        fields = [
            'id', 'name', 'certificate_type', 'certificate_type_display',
            'header_text', 'body_template', 'footer_text',
            'style_config', 'include_school_logo', 'include_school_seal',
            'include_qr_code', 'signature_lines',
            'number_prefix', 'number_format', 'validity_days',
            'is_active', 'created_at', 'updated_at',
            'created_by', 'created_by_name'
        ]
        read_only_fields = ['created_at', 'updated_at', 'created_by']

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.get_full_name() or obj.created_by.username
        return None


class CertificateTemplateCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating/updating templates"""

    class Meta:
        model = CertificateTemplate
        fields = [
            'name', 'certificate_type', 'header_text', 'body_template',
            'footer_text', 'style_config', 'include_school_logo',
            'include_school_seal', 'include_qr_code', 'signature_lines',
            'number_prefix', 'number_format', 'validity_days', 'is_active'
        ]

    def validate_number_format(self, value):
        from .models import validate_number_format
        try:
            validate_number_format(value)
        except ValueError as e:
            raise serializers.ValidationError(str(e))
        return value

    def validate(self, attrs):
        request = self.context.get('request')
        organization = getattr(request, 'organization', None)
        cert_type = attrs.get('certificate_type')
        if organization is not None and cert_type:
            qs = CertificateTemplate.all_objects.filter(
                organization=organization, certificate_type=cert_type
            )
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError(
                    {'certificate_type': 'A template of this type already exists.'}
                )
        return attrs

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)


# ==============================================================================
# CERTIFICATE REQUEST SERIALIZERS
# ==============================================================================

class CertificateRequestListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing requests"""
    student_name = serializers.SerializerMethodField()
    certificate_type = serializers.CharField(
        source='template.certificate_type',
        read_only=True
    )
    certificate_type_display = serializers.CharField(
        source='template.get_certificate_type_display',
        read_only=True
    )
    status_display = serializers.CharField(
        source='get_status_display',
        read_only=True
    )
    requested_by_name = serializers.SerializerMethodField()

    class Meta:
        model = CertificateRequest
        fields = [
            'id', 'student', 'student_name', 'template',
            'certificate_type', 'certificate_type_display',
            'status', 'status_display', 'purpose',
            'requested_by', 'requested_by_name', 'requested_at'
        ]

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_requested_by_name(self, obj):
        if obj.requested_by:
            return obj.requested_by.get_full_name() or obj.requested_by.username
        return None


class CertificateRequestDetailSerializer(serializers.ModelSerializer):
    """Full request serializer"""
    student_name = serializers.SerializerMethodField()
    student_admission_number = serializers.CharField(
        source='student.admission_number',
        read_only=True
    )
    certificate_type = serializers.CharField(
        source='template.certificate_type',
        read_only=True
    )
    certificate_type_display = serializers.CharField(
        source='template.get_certificate_type_display',
        read_only=True
    )
    status_display = serializers.CharField(
        source='get_status_display',
        read_only=True
    )
    requested_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()
    certificate_number = serializers.CharField(
        source='certificate.certificate_number',
        read_only=True,
        allow_null=True
    )

    class Meta:
        model = CertificateRequest
        fields = [
            'id', 'student', 'student_name', 'student_admission_number',
            'template', 'certificate_type', 'certificate_type_display',
            'purpose', 'additional_info',
            'status', 'status_display',
            'requested_by', 'requested_by_name', 'requested_at',
            'approved_by', 'approved_by_name', 'approved_at',
            'rejection_reason', 'certificate', 'certificate_number',
            'updated_at'
        ]
        read_only_fields = [
            'requested_by', 'requested_at', 'approved_by', 'approved_at',
            'certificate', 'updated_at'
        ]

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_requested_by_name(self, obj):
        if obj.requested_by:
            return obj.requested_by.get_full_name() or obj.requested_by.username
        return None

    def get_approved_by_name(self, obj):
        if obj.approved_by:
            return obj.approved_by.get_full_name() or obj.approved_by.username
        return None


class CertificateRequestCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating certificate requests"""

    class Meta:
        model = CertificateRequest
        fields = ['student', 'template', 'purpose', 'additional_info']

    def validate(self, attrs):
        from accounts.permissions import get_role
        from fees.access import linked_students
        request = self.context['request']
        student, template = attrs['student'], attrs['template']
        ensure_same_organization(request, student, template)
        if get_role(request.user) in ('parent', 'student'):
            if not linked_students(request.user).filter(pk=student.pk).exists():
                raise serializers.ValidationError(
                    {'student': 'You can only request certificates for your own children.'}
                )
        if not template.is_active:
            raise serializers.ValidationError({'template': 'This template is not active.'})
        return attrs

    def create(self, validated_data):
        validated_data['requested_by'] = self.context['request'].user
        return super().create(validated_data)


class CertificateRequestApproveSerializer(serializers.Serializer):
    """Serializer for approving requests"""
    pass  # No additional data needed


class CertificateRequestRejectSerializer(serializers.Serializer):
    """Serializer for rejecting requests"""
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True)


# ==============================================================================
# CERTIFICATE SERIALIZERS
# ==============================================================================

class CertificateListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing certificates"""
    student_name = serializers.SerializerMethodField()
    certificate_type = serializers.CharField(
        source='template.certificate_type',
        read_only=True
    )
    certificate_type_display = serializers.CharField(
        source='template.get_certificate_type_display',
        read_only=True
    )
    is_expired = serializers.SerializerMethodField()

    class Meta:
        model = Certificate
        fields = [
            'id', 'certificate_number', 'student', 'student_name',
            'template', 'certificate_type', 'certificate_type_display',
            'issued_date', 'valid_until', 'is_valid', 'is_expired',
            'revoked_at', 'revocation_reason',
            'verification_count', 'created_at'
        ]

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_is_expired(self, obj):
        if obj.valid_until is None:
            return False
        from django.utils import timezone
        return obj.valid_until < timezone.now().date()


class CertificateDetailSerializer(serializers.ModelSerializer):
    """Full certificate serializer"""
    student_name = serializers.SerializerMethodField()
    student_admission_number = serializers.CharField(
        source='student.admission_number',
        read_only=True
    )
    certificate_type = serializers.CharField(
        source='template.certificate_type',
        read_only=True
    )
    certificate_type_display = serializers.CharField(
        source='template.get_certificate_type_display',
        read_only=True
    )
    issued_by_name = serializers.SerializerMethodField()
    revoked_by_name = serializers.SerializerMethodField()
    is_expired = serializers.SerializerMethodField()
    verification_url = serializers.CharField(
        source='get_verification_url',
        read_only=True
    )

    class Meta:
        model = Certificate
        fields = [
            'id', 'certificate_number', 'verification_code',
            'student', 'student_name', 'student_admission_number',
            'template', 'certificate_type', 'certificate_type_display',
            'content_data', 'rendered_content',
            'qr_code_image', 'verification_url',
            'issued_date', 'valid_until', 'is_valid', 'is_expired',
            'revoked_at', 'revoked_by', 'revoked_by_name', 'revocation_reason',
            'issued_by', 'issued_by_name',
            'verification_count', 'last_verified_at',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'certificate_number', 'verification_code', 'qr_code_image',
            'verification_count', 'last_verified_at',
            'revoked_at', 'revoked_by', 'created_at', 'updated_at'
        ]

    def get_student_name(self, obj):
        return f"{obj.student.first_name} {obj.student.last_name}"

    def get_issued_by_name(self, obj):
        if obj.issued_by:
            return obj.issued_by.get_full_name() or obj.issued_by.username
        return None

    def get_revoked_by_name(self, obj):
        if obj.revoked_by:
            return obj.revoked_by.get_full_name() or obj.revoked_by.username
        return None

    def get_is_expired(self, obj):
        if obj.valid_until is None:
            return False
        from django.utils import timezone
        return obj.valid_until < timezone.now().date()


class CertificateIssueSerializer(serializers.Serializer):
    """Serializer for directly issuing a certificate"""
    student_id = serializers.UUIDField()
    template_id = serializers.UUIDField()
    additional_data = serializers.JSONField(required=False, default=dict)


class CertificateRevokeSerializer(serializers.Serializer):
    """Serializer for revoking a certificate"""
    reason = serializers.CharField(max_length=500, required=True)


# ==============================================================================
# VERIFICATION SERIALIZERS
# ==============================================================================

class CertificateVerifySerializer(serializers.Serializer):
    """Serializer for verification request"""
    verification_code = serializers.CharField(max_length=64)


class CertificateVerificationResultSerializer(serializers.Serializer):
    """Serializer for verification result"""
    is_valid = serializers.BooleanField()
    certificate_number = serializers.CharField()
    certificate_type = serializers.CharField()
    certificate_type_display = serializers.CharField()
    student_name = serializers.CharField()
    issued_date = serializers.DateField()
    valid_until = serializers.DateField(allow_null=True)
    is_expired = serializers.BooleanField()
    is_revoked = serializers.BooleanField()
    revocation_reason = serializers.CharField(allow_null=True, allow_blank=True)
    school_name = serializers.CharField()


class CertificateVerificationLogSerializer(serializers.ModelSerializer):
    """Serializer for verification logs"""
    certificate_number = serializers.CharField(
        source='certificate.certificate_number',
        read_only=True
    )

    class Meta:
        model = CertificateVerificationLog
        fields = [
            'id', 'certificate', 'certificate_number',
            'verified_at', 'ip_address', 'user_agent',
            'verified_by_user', 'verification_result', 'failure_reason'
        ]
