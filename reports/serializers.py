"""
Reports App Serializers
"""

from kaksha.private_files import sign_file_url
from rest_framework import serializers
from django.contrib.auth.models import User
from tenants.mixins import ensure_same_organization
from .models import ReportTemplate, GeneratedReport, ReportCard, ReportCardTemplate


class ReportTemplateSerializer(serializers.ModelSerializer):
    """Serializer for report templates."""

    report_type_display = serializers.CharField(source='get_report_type_display', read_only=True)

    class Meta:
        model = ReportTemplate
        fields = [
            'id',
            'name',
            'report_type',
            'report_type_display',
            'description',
            'parameters',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class GeneratedReportSerializer(serializers.ModelSerializer):
    """Serializer for generated reports."""

    template_name = serializers.CharField(source='template.name', read_only=True)
    generated_by_username = serializers.CharField(source='generated_by.username', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    format_display = serializers.CharField(source='get_format_display', read_only=True)
    is_ready = serializers.BooleanField(read_only=True)

    class Meta:
        model = GeneratedReport
        fields = [
            'id',
            'template',
            'template_name',
            'generated_by',
            'generated_by_username',
            'parameters_used',
            'file_path',
            'format',
            'format_display',
            'status',
            'status_display',
            'error_message',
            'created_at',
            'completed_at',
            'is_ready',
        ]
        read_only_fields = [
            'id',
            'generated_by',
            'file_path',
            'status',
            'error_message',
            'created_at',
            'completed_at',
        ]


# Report data serializers for different report types

    def validate_template(self, value):
        request = self.context.get('request')
        if request is not None:
            ensure_same_organization(request, value)
        return value

class StudentReportSerializer(serializers.Serializer):
    """Serializer for student report data."""
    admission_number = serializers.CharField()
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    full_name = serializers.CharField()
    date_of_birth = serializers.DateField()
    gender = serializers.CharField()
    current_section = serializers.CharField()
    roll_number = serializers.CharField()
    email = serializers.EmailField()
    phone = serializers.CharField()
    status = serializers.CharField()


class AttendanceReportSerializer(serializers.Serializer):
    """Serializer for attendance report data."""
    student_name = serializers.CharField()
    admission_number = serializers.CharField()
    section = serializers.CharField()
    date = serializers.DateField()
    status = serializers.CharField()
    total_days = serializers.IntegerField(required=False)
    present_days = serializers.IntegerField(required=False)
    absent_days = serializers.IntegerField(required=False)
    attendance_percentage = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)


class FeeReportSerializer(serializers.Serializer):
    """Serializer for fee report data."""
    student_name = serializers.CharField()
    admission_number = serializers.CharField()
    section = serializers.CharField()
    fee_category = serializers.CharField()
    base_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    discount_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    late_fee_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    final_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    paid_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    balance_due = serializers.DecimalField(max_digits=10, decimal_places=2)
    status = serializers.CharField()
    due_date = serializers.DateField()
    student_id = serializers.CharField(required=False)
    days_overdue = serializers.IntegerField(required=False)
    parent_name = serializers.CharField(required=False, allow_blank=True)
    parent_contact = serializers.CharField(required=False, allow_null=True, allow_blank=True)


class AcademicReportSerializer(serializers.Serializer):
    """Serializer for academic report data."""
    student_name = serializers.CharField()
    admission_number = serializers.CharField()
    section = serializers.CharField()
    subject = serializers.CharField()
    exam_type = serializers.CharField()
    marks_obtained = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)
    max_marks = serializers.DecimalField(max_digits=5, decimal_places=2)
    percentage = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)
    grade = serializers.CharField(required=False)
    is_absent = serializers.BooleanField(required=False)
    rank = serializers.IntegerField(required=False, allow_null=True)


class DashboardStatsSerializer(serializers.Serializer):
    """Serializer for dashboard statistics."""
    total_students = serializers.IntegerField()
    active_students = serializers.IntegerField()
    total_staff = serializers.IntegerField()
    total_sections = serializers.IntegerField()
    today_attendance_percentage = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)
    monthly_fee_collection = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    pending_fee_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    low_attendance_students = serializers.IntegerField(required=False)


# Report Card Serializers

class ReportCardTemplateSerializer(serializers.ModelSerializer):
    """Serializer for report card templates."""

    class Meta:
        model = ReportCardTemplate
        fields = [
            'id',
            'name',
            'description',
            'show_school_logo',
            'show_principal_signature',
            'principal_signature',
            'show_attendance',
            'show_remarks',
            'show_class_teacher_comments',
            'show_grades',
            'show_ranks',
            'show_percentages',
            'page_size',
            'orientation',
            'layout_config',
            'is_default',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class ReportCardSerializer(serializers.ModelSerializer):
    """Serializer for report cards."""

    student_name = serializers.CharField(source='student.full_name', read_only=True)
    student_admission_number = serializers.CharField(source='student.admission_number', read_only=True)
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    section_name = serializers.CharField(source='section.full_name', read_only=True)
    template_name = serializers.CharField(source='template.name', read_only=True)
    generated_by_username = serializers.CharField(source='generated_by.username', read_only=True)
    exam_type_names = serializers.SerializerMethodField()

    class Meta:
        model = ReportCard
        fields = [
            'id',
            'student',
            'student_name',
            'student_admission_number',
            'academic_year',
            'academic_year_name',
            'section',
            'section_name',
            'term',
            'exam_types',
            'exam_type_names',
            'template',
            'template_name',
            'pdf_file',
            'total_marks',
            'max_marks',
            'percentage',
            'overall_grade',
            'class_rank',
            'attendance_percentage',
            'days_present',
            'total_days',
            'class_teacher_remarks',
            'principal_remarks',
            'generated_by',
            'generated_by_username',
            'generated_at',
            'is_published',
            'published_at',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'pdf_file',
            'generated_by',
            'generated_at',
            'created_at',
            'updated_at',
        ]

    def validate(self, attrs):
        request = self.context.get('request')
        if request is not None:
            ensure_same_organization(request, attrs.get('student'), attrs.get('academic_year'), attrs.get('template'))
            ensure_same_organization(request, attrs.get('section'), attr='academic_year.organization_id')
            ensure_same_organization(request, *attrs.get('exam_types', []))
        return attrs

    def get_exam_type_names(self, obj):
        """Get exam type names."""
        return [exam_type.name for exam_type in obj.exam_types.all()]


class ReportCardGenerateSerializer(serializers.Serializer):
    """Serializer for report card generation request."""

    student_id = serializers.UUIDField(required=False, help_text="Student ID for individual generation")
    section_id = serializers.UUIDField(required=False, help_text="Section ID for bulk generation")
    academic_year_id = serializers.UUIDField(required=True, help_text="Academic year ID")
    term = serializers.CharField(required=True, help_text="Term name (e.g., 'Term 1', 'Half Yearly')")
    exam_type_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=True,
        help_text="List of exam type IDs to include"
    )
    template_id = serializers.UUIDField(required=False, help_text="Template ID (uses default if not provided)")
    class_teacher_remarks = serializers.CharField(required=False, allow_blank=True)
    principal_remarks = serializers.CharField(required=False, allow_blank=True)
    publish = serializers.BooleanField(default=False, help_text="Publish to parents immediately")

    def validate(self, data):
        """Validate that either student_id or section_id is provided."""
        if not data.get('student_id') and not data.get('section_id'):
            raise serializers.ValidationError(
                "Either student_id or section_id must be provided"
            )
        if data.get('student_id') and data.get('section_id'):
            raise serializers.ValidationError(
                "Cannot specify both student_id and section_id"
            )
        return data


class ReportCardDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for report cards with subject marks."""

    student_name = serializers.CharField(source='student.full_name', read_only=True)
    student_admission_number = serializers.CharField(source='student.admission_number', read_only=True)
    student_photo = serializers.SerializerMethodField()
    academic_year_name = serializers.CharField(source='academic_year.name', read_only=True)
    section_name = serializers.CharField(source='section.full_name', read_only=True)
    template_name = serializers.CharField(source='template.name', read_only=True)
    subject_marks = serializers.SerializerMethodField()
    exam_type_names = serializers.SerializerMethodField()

    class Meta:
        model = ReportCard
        fields = [
            'id',
            'student',
            'student_name',
            'student_admission_number',
            'student_photo',
            'academic_year',
            'academic_year_name',
            'section',
            'section_name',
            'term',
            'exam_types',
            'exam_type_names',
            'template',
            'template_name',
            'pdf_file',
            'subject_marks',
            'total_marks',
            'max_marks',
            'percentage',
            'overall_grade',
            'class_rank',
            'attendance_percentage',
            'days_present',
            'total_days',
            'class_teacher_remarks',
            'principal_remarks',
            'generated_by',
            'generated_at',
            'is_published',
            'published_at',
            'created_at',
            'updated_at',
        ]

    def get_student_photo(self, obj):
        """Get student's current photo URL."""
        photo = obj.student.get_current_photo()
        if photo and photo.image:
            request = self.context.get('request')
            if request:
                return sign_file_url(request, photo.image)
        return None

    def get_subject_marks(self, obj):
        """Get all subject marks for the exams in this report card."""
        from academics.models import StudentMark, Exam

        exam_types = obj.exam_types.all()
        exams = Exam.objects.filter(
            academic_year=obj.academic_year,
            exam_type__in=exam_types,
            grade=obj.section.grade
        ).select_related('subject', 'exam_type')

        marks_data = []
        for exam in exams:
            try:
                mark = StudentMark.objects.get(exam=exam, student=obj.student)
                marks_data.append({
                    'subject': exam.subject.name,
                    'subject_code': exam.subject.code,
                    'exam_type': exam.exam_type.name,
                    'marks_obtained': mark.marks_obtained,
                    'max_marks': exam.max_marks,
                    'percentage': mark.percentage,
                    'grade': mark.grade,
                    'is_absent': mark.is_absent,
                    'remarks': mark.remarks,
                })
            except StudentMark.DoesNotExist:
                marks_data.append({
                    'subject': exam.subject.name,
                    'subject_code': exam.subject.code,
                    'exam_type': exam.exam_type.name,
                    'marks_obtained': None,
                    'max_marks': exam.max_marks,
                    'percentage': None,
                    'grade': '',
                    'is_absent': False,
                    'remarks': 'Not evaluated',
                })

        return marks_data

    def get_exam_type_names(self, obj):
        """Get exam type names."""
        return [exam_type.name for exam_type in obj.exam_types.all()]


class ClassPerformanceSerializer(serializers.Serializer):
    """Serializer for class performance analytics."""

    section_id = serializers.UUIDField()
    section_name = serializers.CharField()
    total_students = serializers.IntegerField()
    average_percentage = serializers.DecimalField(max_digits=5, decimal_places=2)
    pass_count = serializers.IntegerField()
    fail_count = serializers.IntegerField()
    pass_percentage = serializers.DecimalField(max_digits=5, decimal_places=2)
    highest_percentage = serializers.DecimalField(max_digits=5, decimal_places=2)
    lowest_percentage = serializers.DecimalField(max_digits=5, decimal_places=2)
    subject_wise_average = serializers.JSONField()


class StudentTrendSerializer(serializers.Serializer):
    """Serializer for student performance trends."""

    student_id = serializers.UUIDField()
    student_name = serializers.CharField()
    admission_number = serializers.CharField()
    trend_data = serializers.ListField(
        child=serializers.DictField()
    )
