"""
Visitor Management Serializers
"""

from kaksha.serializer_fields import SignedImageField
from rest_framework import serializers
from .models import VisitorPurpose, Visitor, VisitorPass, VisitorFeedback
from hr.models import EmployeeProfile
from django.contrib.auth.models import User

from tenants.mixins import ensure_same_organization
from .validators import image_upload_validator, document_upload_validator


class VisitorPurposeSerializer(serializers.ModelSerializer):
    """Serializer for visitor purposes."""

    class Meta:
        model = VisitorPurpose
        fields = [
            'id', 'name', 'category', 'description',
            'requires_approval', 'color', 'is_active',
            'display_order', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class VisitorSerializer(serializers.ModelSerializer):
    """Serializer for visitor profiles."""
    total_visits = serializers.IntegerField(read_only=True)
    last_visit_date = serializers.SerializerMethodField()

    class Meta:
        model = Visitor
        fields = [
            'id', 'name', 'phone', 'email', 'gender',
            'company', 'address', 'id_proof_type', 'id_proof_number',
            'id_proof_document', 'photo', 'is_blacklisted',
            'blacklist_reason', 'is_whitelisted', 'notes',
            'total_visits', 'last_visit_date',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'total_visits', 'last_visit_date', 'created_at', 'updated_at']

    def validate_id_proof_document(self, value):
        return document_upload_validator(value)

    def validate_photo(self, value):
        return image_upload_validator(value)

    def get_last_visit_date(self, obj):
        """Get the date of the last visit."""
        last_visit = obj.last_visit
        if last_visit and last_visit.check_in_time:
            return last_visit.check_in_time.date()
        return None


class HostSerializer(serializers.ModelSerializer):
    """Simplified serializer for employee host information."""
    full_name = serializers.CharField(source='user.get_full_name', read_only=True)
    email = serializers.EmailField(source='user.email', read_only=True)
    department_name = serializers.CharField(source='department.name', read_only=True)
    designation_name = serializers.CharField(source='designation.name', read_only=True)

    class Meta:
        model = EmployeeProfile
        fields = ['id', 'full_name', 'email', 'employee_code', 'department_name', 'designation_name']


class VisitorPassListSerializer(serializers.ModelSerializer):
    """Simplified serializer for visitor pass list view."""
    visitor_name = serializers.CharField(source='visitor.name', read_only=True)
    visitor_phone = serializers.CharField(source='visitor.phone', read_only=True)
    purpose_name = serializers.CharField(source='purpose.name', read_only=True)
    purpose_color = serializers.CharField(source='purpose.color', read_only=True)
    host_name = serializers.CharField(source='host.user.get_full_name', read_only=True, allow_null=True)
    duration_display = serializers.CharField(read_only=True)
    is_currently_inside = serializers.BooleanField(read_only=True)

    class Meta:
        model = VisitorPass
        fields = [
            'id', 'pass_number', 'visitor_name', 'visitor_phone',
            'purpose_name', 'purpose_color', 'host_name',
            'expected_date', 'expected_time', 'check_in_time',
            'check_out_time', 'status', 'duration_display',
            'is_currently_inside', 'created_at'
        ]


class VisitorPassDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for visitor pass with all relations."""
    visitor = VisitorSerializer(read_only=True)
    visitor_id = serializers.UUIDField(write_only=True)
    purpose = VisitorPurposeSerializer(read_only=True)
    purpose_id = serializers.UUIDField(write_only=True)
    host = HostSerializer(read_only=True)
    host_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)

    check_in_by_name = serializers.CharField(source='check_in_by.get_full_name', read_only=True, allow_null=True)
    check_out_by_name = serializers.CharField(source='check_out_by.get_full_name', read_only=True, allow_null=True)
    approved_by_name = serializers.CharField(source='approved_by.get_full_name', read_only=True, allow_null=True)
    created_by_name = serializers.CharField(source='created_by.get_full_name', read_only=True, allow_null=True)

    duration = serializers.IntegerField(read_only=True)
    duration_display = serializers.CharField(read_only=True)
    is_currently_inside = serializers.BooleanField(read_only=True)

    class Meta:
        model = VisitorPass
        fields = [
            'id', 'pass_number', 'visitor', 'visitor_id', 'purpose', 'purpose_id',
            'purpose_details', 'host', 'host_id', 'host_notified', 'host_notification_time',
            'is_pre_registered', 'expected_date', 'expected_time',
            'check_in_time', 'check_in_by', 'check_in_by_name', 'check_in_photo',
            'check_out_time', 'check_out_by', 'check_out_by_name',
            'status', 'items_brought_in', 'items_taken_out',
            'vehicle_number', 'vehicle_type', 'requires_approval',
            'approved_by', 'approved_by_name', 'approved_at', 'approval_notes',
            'denied_reason', 'remarks', 'duration', 'duration_display',
            'is_currently_inside', 'created_at', 'updated_at',
            'created_by', 'created_by_name'
        ]
        read_only_fields = [
            'id', 'pass_number', 'host_notified', 'host_notification_time',
            'check_in_time', 'check_in_by', 'check_out_time', 'check_out_by',
            'approved_by', 'approved_at', 'created_at', 'updated_at', 'created_by'
        ]

    def validate(self, attrs):
        request = self.context.get('request')
        if request is not None:
            from .models import Visitor, VisitorPurpose
            visitor = purpose = host = None
            if attrs.get('visitor_id'):
                visitor = Visitor.objects.filter(pk=attrs['visitor_id']).first()
                if visitor is None:
                    raise serializers.ValidationError({'visitor_id': 'Visitor not found.'})
            if attrs.get('purpose_id'):
                purpose = VisitorPurpose.objects.filter(pk=attrs['purpose_id']).first()
                if purpose is None:
                    raise serializers.ValidationError({'purpose_id': 'Purpose not found.'})
            if attrs.get('host_id'):
                host = EmployeeProfile.objects.filter(pk=attrs['host_id']).select_related('user__profile').first()
                if host is None:
                    raise serializers.ValidationError({'host_id': 'Host not found.'})
            ensure_same_organization(request, visitor, purpose)
            ensure_same_organization(request, host, attr='user.profile.organization_id')
        return attrs

    def create(self, validated_data):
        """Create visitor pass and set created_by."""
        request = self.context.get('request')
        if request and hasattr(request, 'user'):
            validated_data['created_by'] = request.user
        return super().create(validated_data)


class VisitorPassCheckInSerializer(serializers.Serializer):
    """Serializer for check-in action."""
    photo = SignedImageField(required=False, allow_null=True, validators=[image_upload_validator])
    items_brought_in = serializers.CharField(required=False, allow_blank=True)
    vehicle_number = serializers.CharField(max_length=20, required=False, allow_blank=True)
    vehicle_type = serializers.CharField(max_length=50, required=False, allow_blank=True)
    remarks = serializers.CharField(required=False, allow_blank=True)


class VisitorPassCheckOutSerializer(serializers.Serializer):
    """Serializer for check-out action."""
    items_taken_out = serializers.CharField(required=False, allow_blank=True)
    remarks = serializers.CharField(required=False, allow_blank=True)


class VisitorPassApproveSerializer(serializers.Serializer):
    """Serializer for approve action."""
    approval_notes = serializers.CharField(required=False, allow_blank=True)


class VisitorPassDenySerializer(serializers.Serializer):
    """Serializer for deny action."""
    denied_reason = serializers.CharField(required=True)


class QuickCheckInSerializer(serializers.Serializer):
    """Serializer for quick check-in (create visitor and pass in one go)."""
    # Visitor details
    visitor_name = serializers.CharField(max_length=200)
    visitor_phone = serializers.CharField(max_length=15)
    visitor_email = serializers.EmailField(required=False, allow_blank=True)
    visitor_photo = SignedImageField(required=False, allow_null=True, validators=[image_upload_validator])

    # ID Proof
    id_proof_type = serializers.ChoiceField(choices=Visitor.ID_PROOF_TYPES)
    id_proof_number = serializers.CharField(max_length=50)

    # Pass details
    purpose_id = serializers.UUIDField()
    purpose_details = serializers.CharField(required=False, allow_blank=True)
    host_id = serializers.UUIDField(required=False, allow_null=True)

    # Optional
    company = serializers.CharField(max_length=200, required=False, allow_blank=True)
    items_brought_in = serializers.CharField(required=False, allow_blank=True)
    vehicle_number = serializers.CharField(max_length=20, required=False, allow_blank=True)
    vehicle_type = serializers.CharField(max_length=50, required=False, allow_blank=True)
    remarks = serializers.CharField(required=False, allow_blank=True)


class VisitorFeedbackSerializer(serializers.ModelSerializer):
    """Serializer for visitor feedback."""
    visitor_pass_number = serializers.CharField(source='visitor_pass.pass_number', read_only=True)

    class Meta:
        model = VisitorFeedback
        fields = [
            'id', 'visitor_pass', 'visitor_pass_number',
            'overall_rating', 'security_rating', 'hospitality_rating',
            'comments', 'suggestions', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_visitor_pass(self, value):
        request = self.context.get('request')
        if request is not None:
            ensure_same_organization(request, value, attr='visitor.organization_id')
        return value


class VisitorReportSerializer(serializers.Serializer):
    """Serializer for visitor reports and statistics."""
    date = serializers.DateField()
    total_visitors = serializers.IntegerField()
    checked_in = serializers.IntegerField()
    checked_out = serializers.IntegerField()
    currently_inside = serializers.IntegerField()
    by_purpose = serializers.DictField()
