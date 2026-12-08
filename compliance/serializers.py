from rest_framework import serializers

from academics.models import AcademicYear, Student
from tenants.mixins import ensure_same_organization

from .models import CertificateSeries, CoScholasticGrade, IssuedCertificate, StudentStatutoryProfile


class StatutoryProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = StudentStatutoryProfile
        fields = ['social_category', 'religion', 'mother_tongue', 'disability', 'is_bpl', 'is_rte',
                  'previous_school', 'updated_at']
        read_only_fields = ['updated_at']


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
