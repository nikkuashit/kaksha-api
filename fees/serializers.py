"""
Fee Management Serializers

Provides serialization for fee types, structures, discounts, student fees, and payments.
"""

from decimal import Decimal
from rest_framework import serializers
from django.utils import timezone
from datetime import date

from tenants.mixins import ensure_same_organization

from .models import (
    FeeType,
    FeeStructure,
    FeeDiscount,
    StudentFee,
    FeePayment,
    FeeReminderLog,
)


# =============================================================================
# FEE TYPE SERIALIZERS
# =============================================================================

class FeeTypeSerializer(serializers.ModelSerializer):
    """Serializer for FeeType model."""
    frequency_display = serializers.CharField(source='get_frequency_display', read_only=True)

    class Meta:
        model = FeeType
        fields = [
            'id', 'name', 'code', 'description',
            'is_recurring', 'frequency', 'frequency_display',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_code(self, value):
        """Ensure code is uppercase."""
        return value.upper()

    def validate(self, attrs):
        # Codes are unique per school (the organization is set by the view,
        # so the model-level unique_together can't be checked by DRF).
        request = self.context.get('request')
        organization = getattr(request, 'organization', None)
        code = attrs.get('code')
        if organization is not None and code:
            qs = FeeType.all_objects.filter(organization=organization, code=code)
            if self.instance is not None:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError({'code': 'A fee type with this code already exists.'})
        return attrs


# =============================================================================
# FEE STRUCTURE SERIALIZERS
# =============================================================================

class FeeStructureSerializer(serializers.ModelSerializer):
    """Serializer for FeeStructure model with nested info."""
    fee_type_name = serializers.CharField(source='fee_type.name', read_only=True)
    fee_type_code = serializers.CharField(source='fee_type.code', read_only=True)
    grade_name = serializers.CharField(source='grade.name', read_only=True)
    grade_number = serializers.IntegerField(source='grade.number', read_only=True)
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    fee_head_name = serializers.CharField(source='fee_head.name', read_only=True, default=None)

    class Meta:
        model = FeeStructure
        fields = [
            'id', 'fee_type', 'fee_type_name', 'fee_type_code', 'fee_head', 'fee_head_name',
            'academic_year', 'academic_year_name',
            'grade', 'grade_name', 'grade_number',
            'amount', 'due_day', 'description', 'frequency', 'is_refundable',
            'late_fee_type', 'grace_days', 'late_fee_per_day', 'max_late_fee',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate(self, attrs):
        request = self.context.get('request')
        ensure_same_organization(request, attrs.get('fee_type'), attrs.get('academic_year'), attrs.get('fee_head'))
        ensure_same_organization(request, attrs.get('grade'), attr='academic_year.organization_id')
        late_type = attrs.get('late_fee_type', getattr(self.instance, 'late_fee_type', 'daily_fixed'))
        value = attrs.get('late_fee_per_day', getattr(self.instance, 'late_fee_per_day', Decimal('0')))
        if late_type == 'percentage_per_month' and value > 100:
            raise serializers.ValidationError({'late_fee_per_day': 'A percentage cannot exceed 100.'})
        if late_type != 'none' and 'late_fee_type' in attrs and value <= 0 and 'late_fee_per_day' in attrs:
            raise serializers.ValidationError({'late_fee_per_day': 'Late fee value must be greater than 0.'})
        return attrs


class BulkFeeStructureSerializer(serializers.Serializer):
    """Serializer for bulk creation of fee structures."""
    fee_type = serializers.UUIDField()
    academic_year = serializers.UUIDField()
    grades = serializers.ListField(
        child=serializers.UUIDField(),
        help_text="List of grade IDs to create fee structures for"
    )
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0.00'))
    due_day = serializers.IntegerField(default=10, min_value=1, max_value=28)
    late_fee_per_day = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        min_value=Decimal('0.00')
    )
    max_late_fee = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        required=False,
        allow_null=True,
        min_value=Decimal('0.00')
    )
    frequency = serializers.ChoiceField(choices=FeeStructure.FREQUENCY_CHOICES, default='yearly')
    late_fee_type = serializers.ChoiceField(choices=FeeStructure.LATE_FEE_TYPE_CHOICES, default='daily_fixed')
    grace_days = serializers.IntegerField(default=0, min_value=0)
    is_refundable = serializers.BooleanField(default=False)
    description = serializers.CharField(required=False, allow_blank=True, default='')


# =============================================================================
# STUDENT FEE SERIALIZERS
# =============================================================================

class StudentFeeSerializer(serializers.ModelSerializer):
    """Serializer for StudentFee model with nested info."""
    student_name = serializers.CharField(source='student.full_name', read_only=True)
    student_admission_number = serializers.CharField(
        source='student.admission_number',
        read_only=True
    )
    fee_type_name = serializers.CharField(
        source='fee_structure.fee_type.name',
        read_only=True
    )
    grade_name = serializers.CharField(source='fee_structure.grade.name', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    payments = serializers.SerializerMethodField()
    # Late fee numbers all come from StudentFee.late_fee_as_of (one helper).
    late_fee_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    total_payable = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    days_overdue = serializers.IntegerField(read_only=True)
    balance = serializers.DecimalField(
        source='amount_due', max_digits=12, decimal_places=2, read_only=True,
        help_text='Outstanding amount INCLUDING any late fee accrued so far.'
    )
    base_balance = serializers.SerializerMethodField()
    applied_discounts = serializers.SerializerMethodField()

    class Meta:
        model = StudentFee
        fields = [
            'id', 'student', 'student_name', 'student_admission_number',
            'fee_structure', 'fee_type_name', 'grade_name',
            'academic_year', 'amount', 'discount', 'final_amount',
            'status', 'status_display', 'due_date',
            'paid_amount', 'balance', 'base_balance', 'late_fee_amount',
            'total_payable', 'days_overdue', 'applied_discounts', 'payments',
            'created_at', 'updated_at'
        ]
        # Payment state is derived from FeePayment rows, never client-writable.
        read_only_fields = ['id', 'balance', 'paid_amount', 'status', 'created_at', 'updated_at']

    def validate(self, attrs):
        request = self.context.get('request')
        ensure_same_organization(request, attrs.get('student'), attrs.get('academic_year'))
        structure = attrs.get('fee_structure')
        if structure is not None:
            ensure_same_organization(request, structure, attr='academic_year.organization_id')
        for name in ('amount', 'discount', 'final_amount'):
            value = attrs.get(name)
            if value is not None and value < 0:
                raise serializers.ValidationError({name: 'Must not be negative.'})
        return attrs

    def get_base_balance(self, obj):
        return str(max(Decimal('0.00'), obj.final_amount - obj.paid_amount))

    def get_applied_discounts(self, obj):
        return [str(d.id) for d in obj.applied_discounts.all()]

    def get_payments(self, obj):
        """Get list of payments for this fee."""
        payments = obj.payments.all()[:5]  # Limit to recent 5
        return [{
            'id': str(p.id),
            'amount': str(p.amount),
            'payment_date': p.payment_date,
            'payment_method': p.payment_method,
            'receipt_number': p.receipt_number
        } for p in payments]


class GenerateFeesSerializer(serializers.Serializer):
    """Serializer for bulk fee generation."""
    academic_year = serializers.UUIDField()
    grade = serializers.UUIDField(required=False, allow_null=True)
    students = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        help_text="List of student IDs. If not provided, generates for all students in grade/year."
    )
    fee_types = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        help_text="List of fee type IDs. If not provided, generates for all fee types."
    )


# =============================================================================
# FEE PAYMENT SERIALIZERS
# =============================================================================

class FeePaymentSerializer(serializers.ModelSerializer):
    """Serializer for FeePayment model."""
    student_name = serializers.CharField(
        source='student_fee.student.full_name',
        read_only=True
    )
    fee_type_name = serializers.CharField(
        source='student_fee.fee_structure.fee_type.name',
        read_only=True
    )
    payment_method_display = serializers.CharField(
        source='get_payment_method_display',
        read_only=True
    )
    created_by_name = serializers.CharField(
        source='created_by.user.get_full_name',
        read_only=True,
        required=False
    )

    class Meta:
        model = FeePayment
        fields = [
            'id', 'student_fee', 'student_name', 'fee_type_name',
            'amount', 'payment_date', 'payment_method', 'payment_method_display',
            'receipt_number', 'transaction_id', 'remarks',
            'created_at', 'created_by', 'created_by_name'
        ]
        read_only_fields = ['id', 'receipt_number', 'created_at', 'created_by']

    def validate_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Payment amount must be greater than 0.")
        return value

    def validate(self, attrs):
        request = self.context.get('request')
        fee = attrs.get('student_fee')
        if fee is not None:
            ensure_same_organization(request, fee, attr='student.organization_id')
            amount = attrs.get('amount')
            if amount is not None and amount > fee.amount_due:
                raise serializers.ValidationError(
                    {'amount': f'Payment amount exceeds balance due of {fee.amount_due}.'}
                )
        return attrs


class CollectPaymentSerializer(serializers.Serializer):
    """Serializer for collecting payment against a student fee."""
    amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    payment_date = serializers.DateField(default=date.today)
    payment_method = serializers.ChoiceField(
        choices=FeePayment.PAYMENT_METHOD_CHOICES,
        default='cash'
    )
    transaction_id = serializers.CharField(required=False, allow_blank=True)
    remarks = serializers.CharField(required=False, allow_blank=True)

    def validate_amount(self, value):
        """Ensure amount is positive."""
        if value <= 0:
            raise serializers.ValidationError("Payment amount must be greater than 0.")
        return value


# =============================================================================
# FEE DISCOUNT SERIALIZERS
# =============================================================================

class FeeDiscountSerializer(serializers.ModelSerializer):
    """Serializer for FeeDiscount model."""
    discount_type_display = serializers.CharField(
        source='get_discount_type_display',
        read_only=True
    )
    criteria_display = serializers.CharField(
        source='get_criteria_display',
        read_only=True
    )
    applicable_fee_type_names = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True, default='')
    is_currently_valid = serializers.SerializerMethodField()
    usage_count = serializers.SerializerMethodField()

    class Meta:
        model = FeeDiscount
        fields = [
            'id', 'name', 'description',
            'discount_type', 'discount_type_display',
            'value', 'criteria', 'criteria_display',
            'applicable_fee_types', 'applicable_fee_type_names',
            'code', 'academic_year', 'academic_year_name', 'valid_from', 'valid_to',
            'is_combinable', 'max_amount', 'is_currently_valid', 'usage_count',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate(self, attrs):
        request = self.context.get('request')
        ensure_same_organization(request, *attrs.get('applicable_fee_types', []))
        ensure_same_organization(request, attrs.get('academic_year'))
        inst = self.instance
        valid_from = attrs.get('valid_from', getattr(inst, 'valid_from', None))
        valid_to = attrs.get('valid_to', getattr(inst, 'valid_to', None))
        if valid_from and valid_to and valid_to < valid_from:
            raise serializers.ValidationError({'valid_to': 'valid_to must be on or after valid_from.'})
        dtype = attrs.get('discount_type', getattr(inst, 'discount_type', 'percentage'))
        value = attrs.get('value', getattr(inst, 'value', Decimal('0')))
        if dtype == 'percentage' and value > 100:
            raise serializers.ValidationError({'value': 'A percentage cannot exceed 100.'})
        code = attrs.get('code')
        organization = getattr(request, 'organization', None)
        if code and organization is not None:
            qs = FeeDiscount.all_objects.filter(organization=organization, code__iexact=code)
            if inst is not None:
                qs = qs.exclude(pk=inst.pk)
            if qs.exists():
                raise serializers.ValidationError({'code': 'A discount with this code already exists.'})
        return attrs

    def validate_code(self, value):
        return value.strip().upper()

    def get_is_currently_valid(self, obj):
        return obj.is_valid_on()

    def get_usage_count(self, obj):
        return obj.student_fees.count()

    def get_applicable_fee_type_names(self, obj):
        """Get names of applicable fee types."""
        return [ft.name for ft in obj.applicable_fee_types.all()]


# =============================================================================
# SUMMARY/REPORT SERIALIZERS
# =============================================================================

class FeeSummarySerializer(serializers.Serializer):
    """Serializer for fee summary/dashboard statistics."""
    total_fees = serializers.DecimalField(max_digits=12, decimal_places=2)
    total_late_fees = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, default=Decimal('0.00'))
    total_collected = serializers.DecimalField(max_digits=12, decimal_places=2)
    total_pending = serializers.DecimalField(max_digits=12, decimal_places=2)
    total_overdue = serializers.DecimalField(max_digits=12, decimal_places=2)

    pending_count = serializers.IntegerField()
    partial_count = serializers.IntegerField()
    paid_count = serializers.IntegerField()
    overdue_count = serializers.IntegerField()

    collection_rate = serializers.DecimalField(max_digits=5, decimal_places=2)


class StudentFeeSummarySerializer(serializers.Serializer):
    """Serializer for individual student fee summary."""
    student_id = serializers.UUIDField()
    student_name = serializers.CharField()
    admission_number = serializers.CharField()
    total_fees = serializers.DecimalField(max_digits=12, decimal_places=2)
    total_paid = serializers.DecimalField(max_digits=12, decimal_places=2)
    total_pending = serializers.DecimalField(max_digits=12, decimal_places=2)
    fee_count = serializers.IntegerField()


# =============================================================================
# FEE REMINDERS
# =============================================================================

class FeeReminderSettingsSerializer(serializers.Serializer):
    enabled = serializers.BooleanField(required=False)
    days_before_due = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=30), required=False, max_length=6)
    overdue_every_days = serializers.IntegerField(required=False, min_value=1, max_value=90)
    max_overdue_reminders = serializers.IntegerField(required=False, min_value=0, max_value=20)
    send_sms = serializers.BooleanField(required=False)
    send_email = serializers.BooleanField(required=False)

    def validate_days_before_due(self, value):
        return sorted(set(value), reverse=True)


class FeeReminderRunSerializer(serializers.Serializer):
    student_fees = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=500)
    dry_run = serializers.BooleanField(required=False, default=False)


class FeeReminderLogSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student_fee.student.full_name', read_only=True)
    fee_name = serializers.CharField(source='student_fee.fee_structure.fee_type.name', read_only=True)

    class Meta:
        model = FeeReminderLog
        fields = ['id', 'student_fee', 'student_name', 'fee_name', 'stage', 'channel',
                  'sent_at', 'success', 'error', 'recipients']
        read_only_fields = fields
