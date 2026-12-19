from django.utils import timezone
from rest_framework import serializers

from academics.models import AcademicYear, Student
from tenants.mixins import ensure_same_organization

from .models import CertificateSeries, CoScholasticGrade, IssuedCertificate, StudentStatutoryProfile


ID_LAST4_MESSAGE = 'Enter only the last 4 digits. Kaksha never stores the full number.'


class StatutoryProfileSerializer(serializers.ModelSerializer):
    """Statutory fields of one student (school admin only).

    * ``is_rte`` / ``rte_reference_no`` are READ-ONLY here: the welfare admission category is the one place RTE is
      recorded (this profile's own flag is only a legacy fallback).
    * ``aadhaar_last4`` is the last 4 digits only, accepted only while a consent is on record; withdrawing the consent
      clears the digits and stamps the withdrawal date.
    """
    is_rte = serializers.SerializerMethodField()
    rte_reference_no = serializers.SerializerMethodField()
    aadhaar_last4 = serializers.CharField(required=False, allow_blank=True, max_length=40)

    class Meta:
        model = StudentStatutoryProfile
        fields = ['social_category', 'religion', 'mother_tongue', 'disability', 'is_bpl', 'is_rte', 'rte_reference_no',
                  'previous_school', 'aadhaar_last4', 'id_consent', 'id_consent_on', 'id_consent_source',
                  'id_consent_withdrawn_on', 'updated_at']
        read_only_fields = ['updated_at', 'id_consent_withdrawn_on']

    def _tag(self, obj):
        return getattr(obj.student, 'admission_category_tag', None) if obj.student_id else None

    def get_is_rte(self, obj):
        tag = self._tag(obj)
        return bool(tag.is_rte) if tag is not None else bool(obj.is_rte)

    def get_rte_reference_no(self, obj):
        tag = self._tag(obj)
        return tag.rte_reference_no if tag is not None else ''

    def validate_aadhaar_last4(self, value):
        digits = ''.join(ch for ch in str(value or '') if ch not in ' -')
        if not digits:
            return ''
        if not digits.isdigit():
            raise serializers.ValidationError('Digits only.')
        if len(digits) > 4:
            raise serializers.ValidationError(ID_LAST4_MESSAGE)
        if len(digits) < 4:
            raise serializers.ValidationError('Enter exactly 4 digits.')
        return digits

    def validate(self, attrs):
        inst = self.instance
        was_on = bool(inst and inst.id_consent)
        consent = attrs.get('id_consent', was_on)
        today = timezone.localdate()
        if consent:
            source = attrs.get('id_consent_source') or (inst.id_consent_source if inst else '')
            if not source:
                raise serializers.ValidationError({'id_consent_source': 'Say where the consent was taken (form, paper or other).'})
            on = attrs.get('id_consent_on') or (inst.id_consent_on if inst else None) or today
            if on > today:
                raise serializers.ValidationError({'id_consent_on': 'The consent date cannot be in the future.'})
            attrs['id_consent_on'] = on
            attrs['id_consent_source'] = source
            attrs['id_consent_withdrawn_on'] = None
        else:
            if attrs.get('aadhaar_last4'):
                raise serializers.ValidationError({'aadhaar_last4': "Record the parent's consent before saving an ID number."})
            attrs['aadhaar_last4'] = ''                 # no consent (or consent withdrawn): nothing is kept
            if was_on:
                attrs['id_consent_withdrawn_on'] = today
        return attrs


class CoScholasticEntrySerializer(serializers.Serializer):
    area = serializers.CharField(max_length=100)
    grade = serializers.ChoiceField(choices=CoScholasticGrade.GRADE_CHOICES)
    remarks = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')


class CoScholasticBulkSerializer(serializers.Serializer):
    student = serializers.UUIDField()
    academic_year = serializers.UUIDField()
    term = serializers.CharField(max_length=100)
    entries = CoScholasticEntrySerializer(many=True, allow_empty=False)


class CoScholasticGradeSerializer(serializers.ModelSerializer):
    class Meta:
        model = CoScholasticGrade
        fields = ['id', 'student', 'academic_year', 'term', 'area', 'grade', 'remarks']


class IssuedCertificateSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.full_name', read_only=True)
    admission_number = serializers.CharField(source='student.admission_number', read_only=True)
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    cert_type_display = serializers.CharField(source='get_cert_type_display', read_only=True)

    class Meta:
        model = IssuedCertificate
        fields = ['id', 'cert_type', 'cert_type_display', 'number', 'serial', 'academic_year',
                  'academic_year_name', 'student', 'student_name', 'admission_number', 'issue_date',
                  'reason', 'last_class', 'conduct', 'remarks', 'is_duplicate', 'duplicate_of',
                  'dues_amount', 'dues_acknowledged', 'status', 'cancelled_at', 'cancel_reason',
                  'created_at']
        read_only_fields = fields


class IssueCertificateSerializer(serializers.Serializer):
    cert_type = serializers.ChoiceField(choices=IssuedCertificate.TYPE_CHOICES)
    student = serializers.UUIDField()
    academic_year = serializers.UUIDField(required=False)
    issue_date = serializers.DateField(required=False)
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')
    last_class = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    conduct = serializers.CharField(max_length=100, required=False, allow_blank=True, default='Good')
    remarks = serializers.CharField(required=False, allow_blank=True, default='')
    acknowledge_dues = serializers.BooleanField(required=False, default=False)
    duplicate_of = serializers.UUIDField(required=False, allow_null=True, default=None)


class CancelSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255)


class SeriesSerializer(serializers.ModelSerializer):
    class Meta:
        model = CertificateSeries
        fields = ['id', 'cert_type', 'academic_year', 'prefix', 'last_number']
        read_only_fields = ['id', 'last_number']
