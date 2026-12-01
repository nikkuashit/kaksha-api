"""
ViewSets for Exam Results and Grading System (FR82, FR83, FR84)
"""

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db import transaction
from django.db import models

from .models import (
    GradingSystem, ExamResult, Section, ExamType, AcademicYear, Student
)
from .serializers import GradingSystemSerializer, ExamResultSerializer
from .permissions import IsAdminOrStaff
from accounts.permissions import IsSchoolAdmin
from tenants.mixins import TenantScopedViewSetMixin, scope_by_organization, ensure_same_organization


# =============================================================================
# EXAM RESULT & GRADING SYSTEM VIEWSETS (FR82, FR83, FR84)
# =============================================================================

class GradingSystemViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for GradingSystem management (FR84).
    School admin can configure grading system with grade names and percentage ranges.
    """
    queryset = GradingSystem.objects.all()
    serializer_class = GradingSystemSerializer
    permission_classes = [IsAdminOrStaff]

    def get_permissions(self):
        # School grading configuration: staff may read, only admins change it
        writes = ('create', 'update', 'partial_update', 'destroy')
        self.permission_classes = [IsSchoolAdmin] if self.action in writes else [IsAdminOrStaff]
        return super().get_permissions()

    def get_queryset(self):
        queryset = scope_by_organization(GradingSystem.objects.all(), self.request)

        # Filters
        name = self.request.query_params.get('name')
        is_default = self.request.query_params.get('is_default')
        is_active = self.request.query_params.get('is_active')

        if name:
            queryset = queryset.filter(name__icontains=name)
        if is_default is not None:
            queryset = queryset.filter(is_default=is_default.lower() == 'true')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset.order_by('name', '-min_percentage')


class ExamResultViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for ExamResult management (FR82, FR83).
    Auto-calculates totals, percentages, grades, and ranks.
    """
    queryset = ExamResult.objects.all()
    serializer_class = ExamResultSerializer
    permission_classes = [IsAdminOrStaff]
    tenant_lookup = 'academic_year__organization'

    def _results(self):
        return scope_by_organization(ExamResult.objects.all(), self.request, self.tenant_lookup)

    def perform_create(self, serializer):
        data = serializer.validated_data
        ensure_same_organization(self.request, data.get('student'))
        ensure_same_organization(self.request, data.get('exam_type'))
        ensure_same_organization(self.request, data.get('academic_year'))
        ensure_same_organization(self.request, data.get('section'), attr='academic_year.organization_id')
        super().perform_create(serializer)

    def perform_update(self, serializer):
        data = serializer.validated_data
        ensure_same_organization(self.request, data.get('student'))
        ensure_same_organization(self.request, data.get('exam_type'))
        ensure_same_organization(self.request, data.get('academic_year'))
        ensure_same_organization(self.request, data.get('section'), attr='academic_year.organization_id')
        super().perform_update(serializer)

    def get_queryset(self):
        queryset = self._results().select_related(
            'student', 'exam_type', 'academic_year', 'section'
        ).all()

        # Filters
        student = self.request.query_params.get('student')
        exam_type = self.request.query_params.get('exam_type')
        academic_year = self.request.query_params.get('academic_year')
        section = self.request.query_params.get('section')
        is_published = self.request.query_params.get('is_published')

        if student:
            queryset = queryset.filter(student_id=student)
        if exam_type:
            queryset = queryset.filter(exam_type_id=exam_type)
        if academic_year:
            queryset = queryset.filter(academic_year_id=academic_year)
        if section:
            queryset = queryset.filter(section_id=section)
        if is_published is not None:
            queryset = queryset.filter(is_published=is_published.lower() == 'true')

        return queryset.order_by('section', 'rank', 'student__roll_number')

    @action(detail=False, methods=['post'], url_path='calculate')
    def calculate_results(self, request):
        """
        Trigger result calculation for a section, exam type, and academic year (FR82, FR83).

        POST /api/academics/exam-results/calculate/
        Body: {
            "section_id": "uuid",
            "exam_type_id": "uuid",
            "academic_year_id": "uuid"
        }
        """
        section_id = request.data.get('section_id')
        exam_type_id = request.data.get('exam_type_id')
        academic_year_id = request.data.get('academic_year_id')

        if not all([section_id, exam_type_id, academic_year_id]):
            return Response({
                'error': 'section_id, exam_type_id, and academic_year_id are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            section = scope_by_organization(
                Section.objects.select_related('grade'), request, 'academic_year__organization'
            ).get(id=section_id)
            exam_type = scope_by_organization(ExamType.objects.all(), request).get(id=exam_type_id)
            academic_year = scope_by_organization(AcademicYear.objects.all(), request).get(id=academic_year_id)
        except (Section.DoesNotExist, ExamType.DoesNotExist, AcademicYear.DoesNotExist,
                DjangoValidationError, ValueError) as e:
            return Response({'error': 'Section, exam type or academic year not found'},
                            status=status.HTTP_404_NOT_FOUND)

        # Get all students in the section
        students = scope_by_organization(
            Student.objects.filter(current_section=section, status='active'), request)

        created_count = 0
        updated_count = 0

        with transaction.atomic():
            for student in students:
                # Create or update ExamResult
                result, created = ExamResult.objects.get_or_create(
                    student=student,
                    exam_type=exam_type,
                    academic_year=academic_year,
                    defaults={'section': section}
                )

                # Calculate totals and grade (save() method triggers auto-calculation)
                result.save()

                if created:
                    created_count += 1
                else:
                    updated_count += 1

        return Response({
            'message': 'Results calculated successfully',
            'section': section.full_name,
            'exam_type': exam_type.name,
            'academic_year': academic_year.name,
            'created': created_count,
            'updated': updated_count
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['post'], url_path='publish')
    def publish_results(self, request):
        """
        Publish exam results for students/parents to view.

        POST /api/academics/exam-results/publish/
        Body: {
            "section_id": "uuid",
            "exam_type_id": "uuid",
            "academic_year_id": "uuid"
        }
        """
        section_id = request.data.get('section_id')
        exam_type_id = request.data.get('exam_type_id')
        academic_year_id = request.data.get('academic_year_id')

        if not all([section_id, exam_type_id, academic_year_id]):
            return Response({
                'error': 'section_id, exam_type_id, and academic_year_id are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        from django.utils import timezone

        results = self._results().filter(
            section_id=section_id,
            exam_type_id=exam_type_id,
            academic_year_id=academic_year_id
        )

        count = results.update(is_published=True, published_at=timezone.now())

        return Response({
            'message': 'Results published successfully',
            'count': count
        }, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='publish')
    def publish_one(self, request, pk=None):
        """
        Publish a single student's result.

        POST /academics/exam-results/{id}/publish/
        """
        from django.utils import timezone

        result = self.get_object()  # tenant-scoped, admin/staff only
        if not result.is_published:
            result.is_published = True
            result.published_at = timezone.now()
            result.save(update_fields=['is_published', 'published_at', 'updated_at'])
        return Response(ExamResultSerializer(result).data, status=status.HTTP_200_OK)

    @action(detail=False, methods=['get'], url_path='section-toppers')
    def section_toppers(self, request):
        """
        Get top 10 students in a section for an exam type.

        GET /api/academics/exam-results/section-toppers/?section_id=<uuid>&exam_type_id=<uuid>&academic_year_id=<uuid>
        """
        section_id = request.query_params.get('section_id')
        exam_type_id = request.query_params.get('exam_type_id')
        academic_year_id = request.query_params.get('academic_year_id')

        if not all([section_id, exam_type_id, academic_year_id]):
            return Response({
                'error': 'section_id, exam_type_id, and academic_year_id are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        results = self._results().filter(
            section_id=section_id,
            exam_type_id=exam_type_id,
            academic_year_id=academic_year_id,
            rank__isnull=False
        ).order_by('rank')[:10]

        serializer = self.get_serializer(results, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='class-performance')
    def class_performance(self, request):
        """
        Get class performance summary for an exam type.

        GET /api/academics/exam-results/class-performance/?section_id=<uuid>&exam_type_id=<uuid>&academic_year_id=<uuid>
        """
        section_id = request.query_params.get('section_id')
        exam_type_id = request.query_params.get('exam_type_id')
        academic_year_id = request.query_params.get('academic_year_id')

        if not all([section_id, exam_type_id, academic_year_id]):
            return Response({
                'error': 'section_id, exam_type_id, and academic_year_id are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        results = self._results().filter(
            section_id=section_id,
            exam_type_id=exam_type_id,
            academic_year_id=academic_year_id
        )

        if not results.exists():
            return Response({
                'message': 'No results found',
                'count': 0
            })

        # Calculate statistics
        total_students = results.count()
        avg_percentage = results.aggregate(avg=models.Avg('percentage'))['avg'] or 0
        highest_percentage = results.aggregate(max=models.Max('percentage'))['max'] or 0
        lowest_percentage = results.aggregate(min=models.Min('percentage'))['min'] or 0

        # Count by grade
        grade_distribution = {}
        for result in results:
            grade = result.grade or 'N/A'
            grade_distribution[grade] = grade_distribution.get(grade, 0) + 1

        return Response({
            'section_id': section_id,
            'exam_type_id': exam_type_id,
            'academic_year_id': academic_year_id,
            'statistics': {
                'total_students': total_students,
                'average_percentage': round(avg_percentage, 2),
                'highest_percentage': round(highest_percentage, 2),
                'lowest_percentage': round(lowest_percentage, 2),
                'grade_distribution': grade_distribution
            }
        })
