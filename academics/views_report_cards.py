"""
ViewSets for Report Cards, Analytics, and PDF Generation

Implements:
- POST /academics/exams/{id}/publish/ - Enhanced with parent notification
- POST /academics/exams/bulk_publish/ - Bulk publish by section
- GET /academics/marks/my_child/{student_id}/ - Parent views child's marks
- GET /academics/report-cards/{student_id}/ - Get report card data
- GET /academics/analytics/class/{section_id}/ - Class analytics
- GET /academics/analytics/student/{student_id}/ - Student performance trends

Note: PDF generation for report cards lives in the `reports` app
(ReportCardViewSet.generate_report_card / generate_bulk), which is
template/theme-aware. The PDF-generation actions that used to live here
were dead code (never wired up by the frontend) and have been removed.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from collections import defaultdict

from django.db.models import Avg, Count, Q, Sum, Max, Min
from django.db import transaction
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from .models import (
    Exam, StudentMark, ExamType, Student, Section, AcademicYear,
    Attendance, ExamResult, GradingScale, Parent, StudentParent
)
from . import attendance_modes
from .models_safety import students_of_parent_profile
from .permissions import IsAdminOrStaff
from accounts.permissions import is_staff_or_admin
import logging

from tenants.mixins import TenantScopedViewSetMixin, scope_by_organization

logger = logging.getLogger(__name__)


def _scoped(request, queryset, lookup='organization'):
    return scope_by_organization(queryset, request, lookup)


def _scoped_student(request, **filters):
    """Queryset of the request school's students."""
    return _scoped(request, Student.objects.select_related(
        'current_section', 'current_section__grade', 'current_section__class_teacher', 'academic_year'
    ).filter(**filters))


def _grade_level_or_section(section):
    """Exams that apply to a section: its own plus grade-level ones (section NULL) of its grade."""
    if section is None:
        return Q(pk__in=[])
    return Q(section=section) | Q(section__isnull=True, grade_id=section.grade_id)


class ReportCardViewSet(TenantScopedViewSetMixin, viewsets.ViewSet):
    """
    ViewSet for Report Card operations.
    Handles report card data retrieval, PDF generation, and bulk operations.
    """
    permission_classes = [IsAuthenticated]

    @action(detail=True, methods=['get'], url_path='(?P<student_id>[^/.]+)')
    def get_report_card(self, request, student_id=None):
        """
        GET /academics/report-cards/{student_id}/

        Get complete report card data for a student.
        Aggregates all exam data for the current academic year.

        Response structure:
        {
            "student": {...},
            "academic_year": "2025-26",
            "subjects": [
                {
                    "name": "Math",
                    "exams": [
                        {"type": "UT1", "marks": 18, "max": 20, "grade": "A"},
                        ...
                    ],
                    "total": 200,
                    "obtained": 180,
                    "percentage": 90.0,
                    "grade": "A+"
                }
            ],
            "totals": {
                "obtained": 450,
                "max": 500,
                "percentage": 90.0,
                "rank": 3,
                "grade": "A+"
            },
            "attendance": {
                "working_days": 220,
                "present": 210,
                "percentage": 95.45
            },
            "remarks": {
                "class_teacher": "...",
                "principal": "..."
            }
        }
        """
        # Check permissions
        user = request.user

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            student = _scoped_student(request).get(id=student_id, status='active')
        except (Student.DoesNotExist, DjangoValidationError, ValueError):
            return Response(
                {'error': 'Student not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Permission check: Admin/Staff can view all, Parents only their children
        if not is_staff_or_admin(request.user):
            if hasattr(user, 'profile') and user.profile.role == 'parent':
                try:
                    parent = Parent.objects.get(user_profile=user.profile)
                    if not students_of_parent_profile(user.profile).filter(id=student_id).exists():
                        return Response(
                            {'error': 'You do not have permission to view this report card'},
                            status=status.HTTP_403_FORBIDDEN
                        )
                except Parent.DoesNotExist:
                    return Response(
                        {'error': 'Parent record not found'},
                        status=status.HTTP_403_FORBIDDEN
                    )
            else:
                return Response(
                    {'error': 'Permission denied'},
                    status=status.HTTP_403_FORBIDDEN
                )

        academic_year = student.academic_year
        section = student.current_section

        # Get all exams for this student's section and academic year
        exams = Exam.objects.filter(
            _grade_level_or_section(section),
            academic_year=academic_year,
            is_published=True,
            is_active=True
        ).select_related('exam_type', 'subject').order_by('exam_type__display_order', 'subject__name')

        # Get all marks for this student
        marks = StudentMark.objects.filter(
            student=student,
            exam__in=exams,
            status='submitted'
        ).select_related('exam', 'exam__exam_type', 'exam__subject')

        # Organize data by subject
        subjects_data = defaultdict(lambda: {
            'name': '',
            'code': '',
            'exams': [],
            'total_max': Decimal('0.00'),
            'total_obtained': Decimal('0.00')
        })

        for mark in marks:
            subject_id = mark.exam.subject.id
            subject_name = mark.exam.subject.name
            subject_code = mark.exam.subject.code

            subjects_data[subject_id]['name'] = subject_name
            subjects_data[subject_id]['code'] = subject_code
            subjects_data[subject_id]['exams'].append({
                'type': mark.exam.exam_type.code,
                'type_name': mark.exam.exam_type.name,
                'marks_obtained': float(mark.marks_obtained) if mark.marks_obtained and not mark.is_absent else 0,
                'max_marks': float(mark.exam.max_marks),
                'is_absent': mark.is_absent,
                'grade': mark.grade,
                'percentage': float(mark.percentage) if mark.percentage else 0,
                'exam_date': mark.exam.exam_date.isoformat() if mark.exam.exam_date else None
            })

            if not mark.is_absent and mark.marks_obtained:
                subjects_data[subject_id]['total_obtained'] += mark.marks_obtained
            subjects_data[subject_id]['total_max'] += mark.exam.max_marks

        # Calculate subject-wise percentages and grades
        subjects_list = []
        grand_total_obtained = Decimal('0.00')
        grand_total_max = Decimal('0.00')

        for subject_id, data in subjects_data.items():
            percentage = (data['total_obtained'] / data['total_max'] * 100) if data['total_max'] > 0 else 0
            grade = self._calculate_grade(percentage)

            subjects_list.append({
                'name': data['name'],
                'code': data['code'],
                'exams': data['exams'],
                'total_max': float(data['total_max']),
                'total_obtained': float(data['total_obtained']),
                'percentage': round(float(percentage), 2),
                'grade': grade
            })

            grand_total_obtained += data['total_obtained']
            grand_total_max += data['total_max']

        # Calculate overall percentage and grade
        overall_percentage = (grand_total_obtained / grand_total_max * 100) if grand_total_max > 0 else 0
        overall_grade = self._calculate_grade(overall_percentage)

        # Get rank from ExamResult if available
        rank = None
        try:
            # Try to get the most recent exam result for overall ranking
            exam_results = ExamResult.objects.filter(
                student=student,
                academic_year=academic_year,
                is_published=True
            ).order_by('-created_at').first()

            if exam_results:
                rank = exam_results.rank
        except Exception:
            logger.warning("Could not determine rank for report card", exc_info=True)

        # Get attendance data
        attendance_data = self._get_attendance_data(student, academic_year)

        # Build response
        report_card_data = {
            'student': {
                'id': str(student.id),
                'name': student.full_name,
                'admission_number': student.admission_number,
                'roll_number': student.roll_number,
                'class': student.current_section.grade.name if student.current_section else '',
                'section': student.current_section.name if student.current_section else '',
                'photo_url': student.current_photo_url,
                'father_name': self._get_father_name(student),
                'date_of_birth': student.date_of_birth.isoformat() if student.date_of_birth else None,
                'blood_group': student.blood_group
            },
            'academic_year': academic_year.name if academic_year else '',
            'subjects': sorted(subjects_list, key=lambda x: x['name']),
            'totals': {
                'obtained': float(grand_total_obtained),
                'max': float(grand_total_max),
                'percentage': round(float(overall_percentage), 2),
                'grade': overall_grade,
                'rank': rank
            },
            'attendance': attendance_data,
            'remarks': {
                'class_teacher': '',  # Can be filled manually
                'principal': ''  # Can be filled manually
            }
        }

        return Response(report_card_data)

    def _calculate_grade(self, percentage):
        """Calculate grade based on percentage using grading scale"""
        try:
            grading_scale = _scoped(
                self.request, GradingScale.objects.filter(is_default=True, is_active=True)
            ).first()
            if grading_scale:
                grade_range = grading_scale.ranges.filter(
                    min_percentage__lte=percentage,
                    max_percentage__gte=percentage
                ).first()
                if grade_range:
                    return grade_range.grade
        except Exception:
            logger.warning("Could not look up grade range", exc_info=True)

        # Fallback grading
        if percentage >= 90:
            return 'A+'
        elif percentage >= 80:
            return 'A'
        elif percentage >= 70:
            return 'B+'
        elif percentage >= 60:
            return 'B'
        elif percentage >= 50:
            return 'C'
        elif percentage >= 40:
            return 'D'
        else:
            return 'F'

    def _get_attendance_data(self, student, academic_year):
        """Calculate attendance statistics for student"""
        attendance_records = Attendance.objects.filter(
            student=student,
            academic_year=academic_year
        )

        days = attendance_modes.day_records(attendance_records, student.organization)
        total_days = len(days)
        present_days = sum(1 for d in days if attendance_modes.is_present(d))

        percentage = (present_days / total_days * 100) if total_days > 0 else 0

        return {
            'working_days': total_days,
            'present': present_days,
            'percentage': round(percentage, 2)
        }

    def _get_father_name(self, student):
        """Get father's name from parent records"""
        try:
            father = Parent.objects.filter(
                pk__in=StudentParent.objects.filter(student=student).values('parent_id'),
                relation='father',
                is_active=True
            ).first()
            if father:
                return f"{father.first_name} {father.last_name}"
        except Exception:
            logger.warning("Could not look up father's name", exc_info=True)
        return 'N/A'


class AnalyticsViewSet(TenantScopedViewSetMixin, viewsets.ViewSet):
    """
    ViewSet for Academic Analytics.
    Provides class and student performance analytics.
    """
    permission_classes = [IsAdminOrStaff]

    def get_permissions(self):
        # student trends: parents may read their own children (checked in the view)
        self.permission_classes = [IsAuthenticated] if self.action == 'student_performance_trends' else [IsAdminOrStaff]
        return super().get_permissions()

    @action(detail=False, methods=['get'], url_path='class/(?P<section_id>[^/.]+)')
    def class_analytics(self, request, section_id=None):
        """
        GET /academics/analytics/class/{section_id}/

        Get comprehensive analytics for a class/section.

        Query params:
        - exam_type_id (optional): Filter by specific exam type
        - academic_year_id (optional): Filter by academic year (defaults to current)

        Response:
        {
            "section": {...},
            "statistics": {
                "total_students": 40,
                "average_percentage": 75.5,
                "pass_rate": 92.5,
                "highest_percentage": 98.0,
                "lowest_percentage": 45.0
            },
            "grade_distribution": {
                "A+": 5,
                "A": 10,
                "B+": 12,
                ...
            },
            "subject_wise_performance": [
                {
                    "subject": "Mathematics",
                    "average": 78.5,
                    "highest": 98,
                    "lowest": 45
                },
                ...
            ],
            "top_performers": [...]
        }
        """
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            section = _scoped(
                request, Section.objects.select_related('grade', 'academic_year'), 'academic_year__organization'
            ).get(id=section_id)
        except (Section.DoesNotExist, DjangoValidationError, ValueError):
            return Response(
                {'error': 'Section not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Get filters
        exam_type_id = request.query_params.get('exam_type_id')
        academic_year_id = request.query_params.get('academic_year_id')

        if academic_year_id:
            try:
                academic_year = _scoped(request, AcademicYear.objects.all()).get(id=academic_year_id)
            except (AcademicYear.DoesNotExist, DjangoValidationError, ValueError):
                academic_year = section.academic_year
        else:
            academic_year = section.academic_year or _scoped(
                request, AcademicYear.objects.filter(is_current=True)).first()

        # Get all students in section
        students = Student.objects.filter(
            current_section=section,
            status='active'
        )

        total_students = students.count()

        if total_students == 0:
            return Response({
                'section': {
                    'id': str(section.id),
                    'name': section.full_name,
                    'grade': section.grade.name
                },
                'message': 'No students in this section',
                'statistics': {}
            })

        # Get exam results for analytics
        results_query = ExamResult.objects.filter(
            section=section,
            academic_year=academic_year,
            is_published=True
        )

        if exam_type_id:
            results_query = results_query.filter(exam_type_id=exam_type_id)

        results = results_query.select_related('student', 'exam_type')

        # Calculate statistics
        if results.exists():
            avg_percentage = results.aggregate(avg=Avg('percentage'))['avg'] or 0
            highest = results.aggregate(max=Max('percentage'))['max'] or 0
            lowest = results.aggregate(min=Min('percentage'))['min'] or 0

            # Pass rate (assuming 40% is passing)
            passed = results.filter(percentage__gte=40).count()
            pass_rate = (passed / results.count() * 100) if results.count() > 0 else 0

            # Grade distribution
            grade_distribution = {}
            for result in results:
                grade = result.grade or 'N/A'
                grade_distribution[grade] = grade_distribution.get(grade, 0) + 1

            # Top performers
            top_performers = results.order_by('-percentage')[:10]
            top_performers_data = [{
                'student_id': str(r.student.id),
                'student_name': r.student.full_name,
                'roll_number': r.student.roll_number,
                'percentage': float(r.percentage),
                'grade': r.grade,
                'rank': r.rank
            } for r in top_performers]
        else:
            avg_percentage = 0
            highest = 0
            lowest = 0
            pass_rate = 0
            grade_distribution = {}
            top_performers_data = []

        # Subject-wise performance
        subject_performance = []
        exams = Exam.objects.filter(
            _grade_level_or_section(section),
            academic_year=academic_year,
            is_published=True
        ).select_related('subject', 'exam_type')

        if exam_type_id:
            exams = exams.filter(exam_type_id=exam_type_id)

        subjects = {}
        for exam in exams:
            subject_id = exam.subject.id
            if subject_id not in subjects:
                subjects[subject_id] = {
                    'name': exam.subject.name,
                    'code': exam.subject.code,
                    'marks': []
                }

        # Get marks for each subject
        marks = StudentMark.objects.filter(
            exam__in=exams,
            status='submitted'
        ).exclude(is_absent=True).select_related('exam__subject')

        for mark in marks:
            subject_id = mark.exam.subject.id
            if subject_id in subjects and mark.percentage:
                subjects[subject_id]['marks'].append(float(mark.percentage))

        # Calculate subject statistics
        for subject_id, data in subjects.items():
            if data['marks']:
                subject_performance.append({
                    'subject': data['name'],
                    'code': data['code'],
                    'average': round(sum(data['marks']) / len(data['marks']), 2),
                    'highest': round(max(data['marks']), 2),
                    'lowest': round(min(data['marks']), 2),
                    'total_submissions': len(data['marks'])
                })

        # Sort by average descending
        subject_performance.sort(key=lambda x: x['average'], reverse=True)

        return Response({
            'section': {
                'id': str(section.id),
                'name': section.full_name,
                'grade': section.grade.name,
                'academic_year': academic_year.name if academic_year else ''
            },
            'statistics': {
                'total_students': total_students,
                'average_percentage': round(float(avg_percentage), 2),
                'pass_rate': round(pass_rate, 2),
                'highest_percentage': round(float(highest), 2),
                'lowest_percentage': round(float(lowest), 2)
            },
            'grade_distribution': grade_distribution,
            'subject_wise_performance': subject_performance,
            'top_performers': top_performers_data
        })

    @action(detail=False, methods=['get'], url_path='at-risk-students')
    def at_risk_students(self, request):
        """
        GET /academics/analytics/at-risk-students/?class_id=<section>&threshold=40&academic_year_id=<id>

        Students of a section whose average percentage is below `threshold`
        (status critical/warning), or who fail a subject while averaging
        above it (status attention). Staff/admin only, own school only.
        """
        from django.core.exceptions import ValidationError as DjangoValidationError
        class_id = request.query_params.get('class_id')
        if not class_id:
            return Response({'error': 'class_id is required'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            threshold = float(request.query_params.get('threshold', 40))
            if threshold != threshold or threshold in (float('inf'), float('-inf')):
                raise ValueError('not finite')
        except (TypeError, ValueError):
            return Response({'error': 'threshold must be a number'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            section = _scoped(
                request, Section.objects.select_related('grade', 'academic_year'), 'academic_year__organization'
            ).get(id=class_id)
        except (Section.DoesNotExist, DjangoValidationError, ValueError):
            return Response({'error': 'Section not found'}, status=status.HTTP_404_NOT_FOUND)

        academic_year_id = request.query_params.get('academic_year_id')
        students = list(_scoped_student(request, current_section=section, status='active'))
        marks = StudentMark.objects.filter(
            student__in=students, exam__in=Exam.objects.filter(_grade_level_or_section(section)),
            status='submitted', is_absent=False, percentage__isnull=False,
        ).select_related('exam')
        if academic_year_id:
            marks = marks.filter(exam__academic_year_id=academic_year_id)
        else:
            marks = marks.filter(exam__academic_year=section.academic_year)

        by_student = defaultdict(lambda: defaultdict(list))
        for mark in marks:
            by_student[mark.student_id][mark.exam.subject_id].append(float(mark.percentage))

        at_risk = []
        for student in students:
            subjects = by_student.get(student.id)
            if not subjects:
                continue
            subject_avgs = [sum(v) / len(v) for v in subjects.values()]
            all_values = [x for v in subjects.values() for x in v]
            average = sum(all_values) / len(all_values)
            failing = sum(1 for a in subject_avgs if a < threshold)
            if average < threshold * 0.75:
                level = 'critical'
            elif average < threshold:
                level = 'warning'
            elif failing:
                level = 'attention'
            else:
                continue
            at_risk.append({
                'student_id': str(student.id),
                'student_name': student.full_name,
                'roll_number': student.roll_number,
                'average_percentage': round(average, 2),
                'failing_subjects': failing,
                'total_subjects': len(subject_avgs),
                'status': level,
            })
        at_risk.sort(key=lambda r: r['average_percentage'])
        return Response({'class_name': section.full_name, 'threshold': threshold, 'students': at_risk})

    @action(detail=False, methods=['get'], url_path='student/(?P<student_id>[^/.]+)')
    def student_performance_trends(self, request, student_id=None):
        """
        GET /academics/analytics/student/{student_id}/

        Get performance trends and analytics for a specific student.

        Response:
        {
            "student": {...},
            "overall_performance": {
                "current_percentage": 85.5,
                "current_grade": "A",
                "current_rank": 5,
                "trend": "improving"  // improving, declining, stable
            },
            "exam_wise_performance": [
                {
                    "exam_type": "UT1",
                    "percentage": 82.0,
                    "grade": "A",
                    "date": "2025-06-15"
                },
                ...
            ],
            "subject_wise_trends": [
                {
                    "subject": "Mathematics",
                    "exams": [...],
                    "average": 85.5,
                    "trend": "improving"
                },
                ...
            ],
            "attendance_summary": {
                "percentage": 95.5,
                "working_days": 200,
                "present": 191
            },
            "strengths": ["Mathematics", "Science"],
            "needs_improvement": ["History"]
        }
        """
        # Check permissions
        user = request.user

        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            student = _scoped_student(request).get(id=student_id, status='active')
        except (Student.DoesNotExist, DjangoValidationError, ValueError):
            return Response(
                {'error': 'Student not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Permission check for parents
        if not is_staff_or_admin(request.user):
            if hasattr(user, 'profile') and user.profile.role == 'parent':
                try:
                    parent = Parent.objects.get(user_profile=user.profile)
                    if not students_of_parent_profile(user.profile).filter(id=student_id).exists():
                        return Response(
                            {'error': 'You do not have permission to view this data'},
                            status=status.HTTP_403_FORBIDDEN
                        )
                except Parent.DoesNotExist:
                    return Response(
                        {'error': 'Parent record not found'},
                        status=status.HTTP_403_FORBIDDEN
                    )
            else:
                return Response({'error': 'Permission denied'}, status=status.HTTP_403_FORBIDDEN)

        academic_year = student.academic_year

        # Get all exam results for this student
        exam_results = ExamResult.objects.filter(
            student=student,
            academic_year=academic_year,
            is_published=True
        ).select_related('exam_type').order_by('created_at')

        # Exam-wise performance
        exam_wise_data = []
        percentages_timeline = []

        for result in exam_results:
            exam_wise_data.append({
                'exam_type': result.exam_type.name,
                'exam_type_code': result.exam_type.code,
                'percentage': float(result.percentage) if result.percentage else 0,
                'grade': result.grade,
                'rank': result.rank,
                'total_obtained': float(result.total_marks_obtained),
                'total_max': float(result.total_max_marks),
                'date': result.created_at.isoformat()
            })

            if result.percentage:
                percentages_timeline.append(float(result.percentage))

        # Calculate trend
        trend = 'stable'
        if len(percentages_timeline) >= 2:
            recent_avg = sum(percentages_timeline[-2:]) / 2
            older_avg = sum(percentages_timeline[:-2]) / len(percentages_timeline[:-2]) if len(percentages_timeline) > 2 else percentages_timeline[0]

            if recent_avg > older_avg + 5:
                trend = 'improving'
            elif recent_avg < older_avg - 5:
                trend = 'declining'

        # Current performance
        current_result = exam_results.last()
        overall_performance = {
            'current_percentage': float(current_result.percentage) if current_result and current_result.percentage else 0,
            'current_grade': current_result.grade if current_result else '',
            'current_rank': current_result.rank if current_result else None,
            'trend': trend
        }

        # Subject-wise trends
        all_marks = StudentMark.objects.filter(
            student=student,
            exam__academic_year=academic_year,
            exam__is_published=True,
            status='submitted'
        ).exclude(is_absent=True).select_related('exam__subject', 'exam__exam_type').order_by('exam__exam_type__display_order')

        subject_trends = defaultdict(lambda: {'exams': [], 'percentages': []})

        for mark in all_marks:
            subject_name = mark.exam.subject.name
            subject_trends[subject_name]['exams'].append({
                'exam_type': mark.exam.exam_type.code,
                'percentage': float(mark.percentage) if mark.percentage else 0,
                'grade': mark.grade,
                'marks_obtained': float(mark.marks_obtained) if mark.marks_obtained else 0,
                'max_marks': float(mark.exam.max_marks)
            })

            if mark.percentage:
                subject_trends[subject_name]['percentages'].append(float(mark.percentage))

        subject_wise_data = []
        strengths = []
        needs_improvement = []

        for subject, data in subject_trends.items():
            avg_percentage = sum(data['percentages']) / len(data['percentages']) if data['percentages'] else 0

            # Determine trend for this subject
            subject_trend = 'stable'
            if len(data['percentages']) >= 2:
                if data['percentages'][-1] > data['percentages'][0] + 10:
                    subject_trend = 'improving'
                elif data['percentages'][-1] < data['percentages'][0] - 10:
                    subject_trend = 'declining'

            subject_wise_data.append({
                'subject': subject,
                'exams': data['exams'],
                'average': round(avg_percentage, 2),
                'trend': subject_trend,
                'latest_percentage': data['percentages'][-1] if data['percentages'] else 0
            })

            # Identify strengths and weaknesses
            if avg_percentage >= 80:
                strengths.append(subject)
            elif avg_percentage < 60:
                needs_improvement.append(subject)

        # Sort by average descending
        subject_wise_data.sort(key=lambda x: x['average'], reverse=True)

        # Get attendance
        attendance_records = Attendance.objects.filter(
            student=student,
            academic_year=academic_year
        )

        days = attendance_modes.day_records(attendance_records, student.organization)
        total_days = len(days)
        present_days = sum(1 for d in days if attendance_modes.is_present(d))
        attendance_percentage = (present_days / total_days * 100) if total_days > 0 else 0

        return Response({
            'student': {
                'id': str(student.id),
                'name': student.full_name,
                'admission_number': student.admission_number,
                'roll_number': student.roll_number,
                'class': student.current_section.full_name if student.current_section else '',
                'photo_url': student.current_photo_url
            },
            'overall_performance': overall_performance,
            'exam_wise_performance': exam_wise_data,
            'subject_wise_trends': subject_wise_data,
            'attendance_summary': {
                'percentage': round(attendance_percentage, 2),
                'working_days': total_days,
                'present': present_days
            },
            'strengths': strengths,
            'needs_improvement': needs_improvement
        })


class ParentMarksViewSet(TenantScopedViewSetMixin, viewsets.ViewSet):
    """
    ViewSet for parents to view their children's marks.
    """
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['get'], url_path='my_child/(?P<student_id>[^/.]+)')
    def view_child_marks(self, request, student_id=None):
        """
        GET /academics/marks/my_child/{student_id}/

        Parents can view their child's marks.
        Only accessible by parents and only for their own children.

        Response includes all published marks for the student.
        """
        user = request.user

        # Verify user is a parent
        if not hasattr(user, 'profile') or user.profile.role != 'parent':
            # Allow admin/staff as well
            if not is_staff_or_admin(user):
                return Response(
                    {'error': 'This endpoint is only for parent users'},
                    status=status.HTTP_403_FORBIDDEN
                )

        # Verify parent has access to this student
        if hasattr(user, 'profile') and user.profile.role == 'parent':
            try:
                parent = Parent.objects.get(user_profile=user.profile)
                if not students_of_parent_profile(user.profile).filter(id=student_id).exists():
                    return Response(
                        {'error': 'You do not have permission to view this student\'s marks'},
                        status=status.HTTP_403_FORBIDDEN
                    )
            except Parent.DoesNotExist:
                return Response(
                    {'error': 'Parent record not found'},
                    status=status.HTTP_404_NOT_FOUND
                )

        # Get student
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            student = _scoped_student(request).get(id=student_id, status='active')
        except (Student.DoesNotExist, DjangoValidationError, ValueError):
            return Response(
                {'error': 'Student not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Get all published marks for the student
        marks = StudentMark.objects.filter(
            student=student,
            exam__is_published=True,
            status='submitted'
        ).select_related(
            'exam',
            'exam__exam_type',
            'exam__subject',
            'exam__academic_year'
        ).order_by('-exam__exam_date', 'exam__subject__name')

        # Organize by exam type and subject
        marks_data = []
        for mark in marks:
            marks_data.append({
                'id': str(mark.id),
                'exam_type': mark.exam.exam_type.name,
                'exam_type_code': mark.exam.exam_type.code,
                'subject': mark.exam.subject.name,
                'subject_code': mark.exam.subject.code,
                'marks_obtained': float(mark.marks_obtained) if mark.marks_obtained and not mark.is_absent else None,
                'max_marks': float(mark.exam.max_marks),
                'percentage': float(mark.percentage) if mark.percentage else None,
                'grade': mark.grade,
                'is_absent': mark.is_absent,
                'exam_date': mark.exam.exam_date.isoformat() if mark.exam.exam_date else None,
                'remarks': mark.remarks
            })

        return Response({
            'student': {
                'id': str(student.id),
                'name': student.full_name,
                'admission_number': student.admission_number,
                'roll_number': student.roll_number,
                'class': student.current_section.full_name if student.current_section else ''
            },
            'academic_year': student.academic_year.name if student.academic_year else '',
            'marks': marks_data,
            'total_exams': marks.count()
        })
