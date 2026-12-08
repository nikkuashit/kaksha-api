from decimal import Decimal

from rest_framework import serializers

from academics.models import Student
from fees.models_heads import FeeHead
from tenants.mixins import ensure_same_organization
from .models import Scholarship, StudentCategory, StudentScholarship


def _grade_name(student):
    sec = student.current_section
    return sec.grade.name if sec and sec.grade_id else ''


class StudentCategorySerializer(serializers.ModelSerializer):
    student = serializers.PrimaryKeyRelatedField(queryset=Student.all_objects.all())
    category_display = serializers.CharField(source='get_category_display', read_only=True)

    class Meta:
        model = StudentCategory
        fields = ['id', 'student', 'category', 'category_display', 'is_rte',
                  'rte_reference_no', 'remarks', 'updated_at']
        read_only_fields = ['id', 'updated_at']
        validators = []  # one row per student: the view upserts

    def validate_student(self, student):
        ensure_same_organization(self.context.get('request'), student)
        if student.deleted_at is not None:
            raise serializers.ValidationError('Student not found.')
        # One category row per student: re-pointing a row at a student who already has one is a clash.
        if self.instance is not None and student.pk != self.instance.student_id:
            if StudentCategory.all_objects.filter(student=student).exclude(pk=self.instance.pk).exists():
                raise serializers.ValidationError('This student already has an admission category.')
        return student

    def validate(self, attrs):
        # POST is an upsert, so an existing row for the student supplies the values left out.
        current = self.instance
        if current is None and attrs.get('student') is not None:
            current = StudentCategory.all_objects.filter(student=attrs['student']).first()
        category = attrs.get('category', getattr(current, 'category', 'general'))
        is_rte = attrs.get('is_rte', getattr(current, 'is_rte', False))
        ref = attrs.get('rte_reference_no', getattr(current, 'rte_reference_no', ''))
        if (category == 'rte' or is_rte) and not str(ref or '').strip():
            raise serializers.ValidationError({'rte_reference_no': 'RTE reference number is required for RTE students.'})
        return attrs


class ScholarshipSerializer(serializers.ModelSerializer):
    applicable_fee_heads = serializers.PrimaryKeyRelatedField(
        many=True, required=False, queryset=FeeHead.all_objects.all())
    award_count = serializers.SerializerMethodField()

    class Meta:
        model = Scholarship
        fields = ['id', 'name', 'sponsor', 'scholarship_type', 'value', 'applicable_fee_heads',
                  'valid_from', 'valid_to', 'description', 'is_active', 'award_count', 'created_at']
        read_only_fields = ['id', 'created_at']

    def get_award_count(self, obj):
        return obj.awards.exclude(status='revoked').count()

    def validate(self, attrs):
        request = self.context.get('request')
        for head in attrs.get('applicable_fee_heads', []):
            ensure_same_organization(request, head)
        stype = attrs.get('scholarship_type', getattr(self.instance, 'scholarship_type', 'percentage'))
        value = attrs.get('value', getattr(self.instance, 'value', Decimal('0')))
        if stype == 'percentage' and value > 100:
            raise serializers.ValidationError({'value': 'A percentage cannot exceed 100.'})
        vf = attrs.get('valid_from', getattr(self.instance, 'valid_from', None))
        vt = attrs.get('valid_to', getattr(self.instance, 'valid_to', None))
        if vf and vt and vt < vf:
            raise serializers.ValidationError({'valid_to': 'Must not be before valid from.'})
        return attrs


class StudentScholarshipSerializer(serializers.ModelSerializer):
    student = serializers.PrimaryKeyRelatedField(queryset=Student.all_objects.all())
    scholarship = serializers.PrimaryKeyRelatedField(queryset=Scholarship.all_objects.all())
    student_name = serializers.CharField(source='student.full_name', read_only=True)
    admission_number = serializers.CharField(source='student.admission_number', read_only=True)
    grade_name = serializers.SerializerMethodField()
    scholarship_name = serializers.CharField(source='scholarship.name', read_only=True)
    scholarship_type = serializers.CharField(source='scholarship.scholarship_type', read_only=True)
    effective_value = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    applied_total = serializers.SerializerMethodField()

    class Meta:
        model = StudentScholarship
        fields = ['id', 'student', 'student_name', 'admission_number', 'grade_name', 'scholarship',
                  'scholarship_name', 'scholarship_type', 'value', 'effective_value', 'status',
                  'remarks', 'awarded_on', 'applied_total']
        read_only_fields = ['id', 'awarded_on']

    def get_grade_name(self, obj):
        return _grade_name(obj.student)

    def get_applied_total(self, obj):
        return str(sum((l.amount for l in obj.lines.all()), Decimal('0.00')))

    def validate(self, attrs):
        request = self.context.get('request')
        inst = self.instance
        student = attrs.get('student', getattr(inst, 'student', None))
        sch = attrs.get('scholarship', getattr(inst, 'scholarship', None))
        ensure_same_organization(request, attrs.get('student'), attrs.get('scholarship'))
        status = attrs.get('status', getattr(inst, 'status', 'active'))
        value = attrs['value'] if 'value' in attrs else getattr(inst, 'value', None)

        creating = inst is None
        moved = (not creating) and (student.pk != inst.student_id or sch.pk != inst.scholarship_id)
        reopened = (not creating) and status != inst.status and status != 'revoked'
        if status != 'revoked' and (creating or moved or reopened):
            if student.deleted_at is not None:
                raise serializers.ValidationError({'student': 'Student not found.'})
            if not sch.is_active:
                raise serializers.ValidationError({'scholarship': 'This scholarship is not active.'})

        if sch.scholarship_type == 'percentage':
            effective = value if value is not None else sch.value
            if effective > 100:
                raise serializers.ValidationError({'value': 'A percentage cannot exceed 100.'})

        if status != 'revoked':
            clash = StudentScholarship.all_objects.filter(student=student, scholarship=sch).exclude(status='revoked')
            if inst is not None:
                clash = clash.exclude(pk=inst.pk)
            if clash.exists():
                raise serializers.ValidationError('This student already holds this scholarship.')
        return attrs
