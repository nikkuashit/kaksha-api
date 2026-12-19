"""
Reports App Views - Report Generation and Analytics
"""

import logging

from tenants.mixins import (
    FeatureGatedViewSetMixin, TenantScopedViewSetMixin, scope_by_organization, require_organization,
)
from tenants.permissions import IsSameTenant
from accounts.permissions import (
    IsStaffOrAdmin, IsSchoolAdmin, get_role, is_school_admin, is_staff_or_admin,
)
from rest_framework.permissions import BasePermission
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.db.models import Count, Sum, Avg, Q, F, Max, Min
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from datetime import datetime, timedelta
from decimal import Decimal

from .models import ReportTemplate, GeneratedReport, ReportCard, ReportCardTemplate
from .serializers import (
    ReportTemplateSerializer,
    GeneratedReportSerializer,
    StudentReportSerializer,
    AttendanceReportSerializer,
    FeeReportSerializer,
    AcademicReportSerializer,
    DashboardStatsSerializer,
    ReportCardTemplateSerializer,
    ReportCardSerializer,
    ReportCardGenerateSerializer,
    ReportCardDetailSerializer,
    ClassPerformanceSerializer,
    StudentTrendSerializer,
)

from academics.models import (
    Student,
    Attendance,
    StudentMark,
    Exam,
    Section,
    AcademicYear,
    AttendanceSettings,
)
from fees.models import StudentFee, FeePayment
from accounts.models import UserProfile
from academics.models import ExamType
from academics import attendance_modes

logger = logging.getLogger(__name__)


# Where each model reaches its school (used by scoped())
_ORG_LOOKUP = {
    'Student': 'organization',
    'AcademicYear': 'organization',
    'AttendanceSettings': 'organization',
    'ExamType': 'organization',
    'UserProfile': 'organization',
    'ReportCardTemplate': 'organization',
    'ReportCard': 'student__organization',
    'Section': 'academic_year__organization',
    'Exam': 'academic_year__organization',
    'Attendance': 'student__organization',
    'StudentMark': 'student__organization',
    'StudentFee': 'student__organization',
    'FeePayment': 'student_fee__student__organization',
}


def default_template(request):
    """The school's default, active report card template. A school that has none (every new school: only the demo seed
    script ever made one) gets a standard one the first time it is needed, so generating never fails for want of it.
    A template the school chose is never replaced."""
    from tenants.mixins import require_organization
    org = require_organization(request)
    template = ReportCardTemplate.all_objects.filter(organization=org, is_default=True, is_active=True).first()
    if template is None:
        template = ReportCardTemplate.all_objects.create(
            organization=org, name='Standard Report Card', is_default=True, is_active=True)
    return template


def scoped(request, model):
    """All rows of `model` that belong to the request's school (fails closed)."""
    return scope_by_organization(model.objects.all(), request, _ORG_LOOKUP[model.__name__])


def _attendance_stats(request, students, **filters):
    """{student_id: (total, present, absent)} for `students` in one query."""
    org = getattr(request, 'organization', None)
    days = attendance_modes.day_records(scoped(request, Attendance).filter(student__in=students, **filters), org)
    out = {}
    for d in days:
        total, present, absent = out.get(d['student_id'], (0, 0, 0))
        out[d['student_id']] = (total + 1, present + (d['status'] == 'present'), absent + (d['status'] == 'absent'))
    return out


def _primary_parents(students):
    """{student_id: Parent} - the primary (else any) parent of each student."""
    from academics.models import StudentParent
    out = {}
    links = StudentParent.objects.filter(student__in=students).select_related('parent').order_by('is_primary')
    for link in links:  # primary last so it wins
        out[link.student_id] = link.parent
    return out


def _parent_contact(parent):
    return (parent.phone or None) if parent else None


def _parent_name(parent):
    return f'{parent.first_name} {parent.last_name}'.strip() if parent else ''


class IsSchoolUser(BasePermission):
    """Staff, admins, parents and students (not drivers or anonymous)."""

    def has_permission(self, request, view):
        return get_role(request.user) in ('school_admin', 'super_admin', 'school_staff', 'parent', 'student')


class ReportsViewSet(FeatureGatedViewSetMixin, viewsets.ViewSet):
    """Base for the function-style report endpoints: staff/admin only, same school only."""
    permission_classes = [IsStaffOrAdmin]

    def get_permissions(self):
        permissions = super().get_permissions()
        permissions.append(IsSameTenant())
        return permissions


class ReportTemplateViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'report_cards'
    """
    ViewSet for managing report templates.
    """
    queryset = ReportTemplate.all_objects.all()
    serializer_class = ReportTemplateSerializer
    permission_classes = [IsStaffOrAdmin]

    def get_permissions(self):
        write = self.action in ('create', 'update', 'partial_update', 'destroy')
        self.permission_classes = [IsSchoolAdmin] if write else [IsStaffOrAdmin]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by report type
        report_type = self.request.query_params.get('report_type', None)
        if report_type:
            queryset = queryset.filter(report_type=report_type)

        # Filter by active status
        is_active = self.request.query_params.get('is_active', None)
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset


class GeneratedReportViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'report_cards'
    """
    ViewSet for managing generated reports.
    """
    tenant_lookup = 'template__organization'
    queryset = GeneratedReport.objects.all()
    serializer_class = GeneratedReportSerializer
    permission_classes = [IsStaffOrAdmin]

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by user's own reports
        if not is_school_admin(self.request.user):
            queryset = queryset.filter(generated_by=self.request.user)

        # Filter by status
        status_filter = self.request.query_params.get('status', None)
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        # Filter by template
        template = self.request.query_params.get('template', None)
        if template:
            queryset = queryset.filter(template_id=template)

        return queryset

    def perform_create(self, serializer):
        require_organization(self.request)
        serializer.save(generated_by=self.request.user)


class StudentReportViewSet(ReportsViewSet):
    required_feature = 'report_cards'
    """
    ViewSet for student-related reports.
    """
    permission_classes = [IsStaffOrAdmin]

    @action(detail=False, methods=['get'])
    def student_list(self, request):
        """
        Export all students with filters.
        Query params: status, section, grade, search
        """
        queryset = scoped(request, Student).all()

        # Apply filters
        status_filter = request.query_params.get('status', None)
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        section_filter = request.query_params.get('section', None)
        if section_filter:
            queryset = queryset.filter(current_section_id=section_filter)

        search = request.query_params.get('search', None)
        if search:
            queryset = queryset.filter(
                Q(first_name__icontains=search) |
                Q(last_name__icontains=search) |
                Q(admission_number__icontains=search)
            )

        # Prepare data
        data = []
        for student in queryset.select_related('current_section'):
            data.append({
                'admission_number': student.admission_number,
                'first_name': student.first_name,
                'last_name': student.last_name,
                'full_name': student.full_name,
                'date_of_birth': student.date_of_birth,
                'gender': student.gender,
                'current_section': str(student.current_section) if student.current_section else 'N/A',
                'roll_number': student.roll_number or 'N/A',
                'email': student.email,
                'phone': student.phone,
                'status': student.status,
            })

        serializer = StudentReportSerializer(data, many=True)
        return Response({
            'count': len(data),
            'results': serializer.data
        })

    @action(detail=True, methods=['get'])
    def student_profile(self, request, pk=None):
        """
        Individual student report with attendance, marks, and fees.
        """
        try:
            student = scoped(request, Student).get(pk=pk)
        except Student.DoesNotExist:
            return Response(
                {'error': 'Student not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Get academic year
        academic_year = student.academic_year
        if not academic_year:
            academic_year = scoped(request, AcademicYear).filter(is_current=True).first()

        # Basic info
        profile_data = {
            'student_info': {
                'admission_number': student.admission_number,
                'first_name': student.first_name,
                'last_name': student.last_name,
                'full_name': student.full_name,
                'date_of_birth': student.date_of_birth,
                'gender': student.gender,
                'current_section': str(student.current_section) if student.current_section else 'N/A',
                'roll_number': student.roll_number or 'N/A',
                'email': student.email,
                'phone': student.phone,
                'status': student.status,
            },
            'attendance_summary': {},
            'academic_summary': {},
            'fee_summary': {},
        }

        # Attendance summary
        if academic_year:
            attendance_records = scoped(request, Attendance).filter(
                student=student,
                academic_year=academic_year
            )
            days = attendance_modes.day_records(attendance_records, student.organization)
            total_days = len(days)
            present_days = sum(1 for d in days if d['status'] == 'present')
            absent_days = sum(1 for d in days if d['status'] == 'absent')

            profile_data['attendance_summary'] = {
                'total_days': total_days,
                'present_days': present_days,
                'absent_days': absent_days,
                'attendance_percentage': round((present_days / total_days * 100), 2) if total_days > 0 else 0
            }

        # Academic summary (recent marks)
        recent_marks = scoped(request, StudentMark).filter(
            student=student
        ).select_related('exam', 'exam__subject', 'exam__exam_type').order_by('-exam__exam_date')[:10]

        profile_data['academic_summary'] = {
            'recent_exams': [
                {
                    'exam': str(mark.exam),
                    'subject': mark.exam.subject.name,
                    'marks_obtained': float(mark.marks_obtained) if mark.marks_obtained else None,
                    'max_marks': float(mark.exam.max_marks),
                    'percentage': float(mark.percentage) if mark.percentage else None,
                    'grade': mark.grade,
                    'is_absent': mark.is_absent,
                }
                for mark in recent_marks
            ]
        }

        # Fee summary
        student_fees = scoped(request, StudentFee).filter(student=student)
        total_fees = student_fees.aggregate(
            total=Sum('final_amount'),
            paid=Sum('paid_amount')
        )

        overdue_amount = sum(
            ((fee.final_amount - fee.paid_amount) for fee in student_fees.filter(status='overdue')), Decimal('0.00'))
        profile_data['fee_summary'] = {
            'total_fee': float(total_fees['total'] or 0),
            'paid_amount': float(total_fees['paid'] or 0),
            'balance_due': float((total_fees['total'] or 0) - (total_fees['paid'] or 0)),
            'pending_fees': student_fees.exclude(status__in=['paid', 'waived', 'cancelled']).count(),
            'overdue_amount': float(overdue_amount),
        }

        # Additive: late days, overall percentage and class rank
        if academic_year:
            profile_data['attendance_summary']['late_days'] = sum(1 for d in days if d['status'] == 'late')
        pcts = [float(m.percentage) for m in recent_marks if m.percentage is not None and not m.is_absent]
        from academics.models import ExamResult
        latest_result = ExamResult.objects.filter(
            student=student, student__organization=student.organization, is_published=True
        ).order_by('-created_at').first()
        profile_data['academic_summary'].update({
            'overall_percentage': round(sum(pcts) / len(pcts), 2) if pcts else None,
            'current_grade': (latest_result.grade if latest_result else
                              (recent_marks[0].grade if recent_marks else '')) or '',
            'rank': latest_result.rank if latest_result else None,
            'exam_count': len(recent_marks),
        })
        profile_data['student_info']['id'] = str(student.id)
        profile_data['student_info']['admission_date'] = student.admission_date
        parent = _primary_parents([student]).get(student.id)
        profile_data['student_info']['parent_name'] = _parent_name(parent) or None
        profile_data['student_info']['parent_contact'] = _parent_contact(parent)

        return Response(profile_data)

    @action(detail=False, methods=['get'])
    def enrollment_summary(self, request):
        """
        Enrollment statistics by grade/section.
        """
        academic_year_id = request.query_params.get('academic_year', None)

        if academic_year_id:
            sections = scoped(request, Section).filter(academic_year_id=academic_year_id)
        else:
            sections = scoped(request, Section).filter(academic_year__is_current=True)

        data = []
        for section in sections.select_related('grade', 'academic_year'):
            student_count = scoped(request, Student).filter(
                current_section=section,
                status='active'
            ).count()

            gender = {g['gender']: g['n'] for g in scoped(request, Student).filter(
                current_section=section, status='active').values('gender').annotate(n=Count('id'))}
            data.append({
                'grade': str(section.grade),
                'section': section.name,
                'academic_year': section.academic_year.name,
                'total_students': student_count,
                'capacity': section.capacity,
                'available_seats': section.available_capacity,
                'male': gender.get('male', 0),
                'female': gender.get('female', 0),
                'other': sum(n for g, n in gender.items() if g not in ('male', 'female')),
            })

        # Additive summary: gender split, new admissions, transfers, monthly trend
        year = None
        if academic_year_id:
            year = scoped(request, AcademicYear).filter(id=academic_year_id).first()
        else:
            year = scoped(request, AcademicYear).filter(is_current=True).first()
        students = scoped(request, Student).all()
        in_year = students.filter(academic_year=year) if year else students
        new_admissions = in_year.filter(
            admission_date__gte=year.start_date, admission_date__lte=year.end_date).count() if year else 0
        left = in_year.filter(status__in=['transferred', 'withdrawn'])
        trend = []
        if year:
            cursor = year.start_date.replace(day=1)
            running = 0
            end = min(year.end_date, timezone.now().date())
            while cursor <= end:
                nxt = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
                new = in_year.filter(admission_date__gte=cursor, admission_date__lt=nxt).count()
                gone = left.filter(updated_at__date__gte=cursor, updated_at__date__lt=nxt).count()
                running += new - gone
                trend.append({'month': cursor.strftime('%b'), 'year': cursor.year,
                              'total': running, 'new': new, 'left': gone})
                cursor = nxt
        genders = {g['gender']: g['n'] for g in in_year.filter(status='active').values('gender').annotate(n=Count('id'))}

        return Response({
            'count': len(data),
            'results': data,
            'new_admissions': new_admissions,
            'transfers_out': left.count(),
            'gender_distribution': {
                'male': genders.get('male', 0), 'female': genders.get('female', 0),
                'other': sum(n for g, n in genders.items() if g not in ('male', 'female')),
            },
            'trend_data': trend,
        })


class AttendanceReportViewSet(ReportsViewSet):
    required_feature = 'report_cards'
    """
    ViewSet for attendance-related reports.
    """
    permission_classes = [IsStaffOrAdmin]

    @action(detail=False, methods=['get'])
    def daily_report(self, request):
        """
        Attendance for a specific date.
        Query params: date (YYYY-MM-DD), section
        """
        date_str = request.query_params.get('date', None)
        if not date_str:
            date_str = timezone.now().date().isoformat()

        try:
            attendance_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            return Response(
                {'error': 'Invalid date format. Use YYYY-MM-DD'},
                status=status.HTTP_400_BAD_REQUEST
            )

        queryset = scoped(request, Attendance).filter(date=attendance_date)

        section_filter = request.query_params.get('section', None)
        if section_filter:
            queryset = queryset.filter(section_id=section_filter)

        period_filter = request.query_params.get('period', None)
        if period_filter:
            queryset = queryset.filter(period_id=period_filter)
        # One row per student: a daily record, or the day's periods rolled up (or one period)
        rows = [r for r in attendance_modes.day_records(queryset, getattr(request, 'organization', None))]
        students = {s.id: s for s in Student.objects.filter(id__in={r['student_id'] for r in rows})}
        sections = {s.id: s for s in Section.objects.filter(id__in={r['section_id'] for r in rows if r['section_id']})}
        rows.sort(key=lambda r: (str(sections.get(r['section_id'], '')), students[r['student_id']].roll_number or ''))
        data = []
        for record in rows:
            student = students[record['student_id']]
            section = sections.get(record['section_id'])
            data.append({
                'student_name': student.full_name,
                'admission_number': student.admission_number,
                'section': str(section) if section else 'N/A',
                'date': record['date'],
                'status': record['status'],
            })

        serializer = AttendanceReportSerializer(data, many=True)
        return Response({
            'mode': attendance_modes.get_mode(getattr(request, 'organization', None)),
            'date': attendance_date,
            'count': len(data),
            'results': serializer.data
        })

    @action(detail=False, methods=['get'])
    def monthly_summary(self, request):
        """
        Monthly attendance statistics by section.
        Query params: month (YYYY-MM), section
        """
        month_str = request.query_params.get('month', None)
        if not month_str:
            month_str = timezone.now().date().strftime('%Y-%m')

        try:
            year, month = month_str.split('-')
            start_date = datetime(int(year), int(month), 1).date()
            if int(month) == 12:
                end_date = datetime(int(year) + 1, 1, 1).date()
            else:
                end_date = datetime(int(year), int(month) + 1, 1).date()
        except (ValueError, AttributeError):
            return Response(
                {'error': 'Invalid month format. Use YYYY-MM'},
                status=status.HTTP_400_BAD_REQUEST
            )

        section_filter = request.query_params.get('section', None)

        # Get sections
        if section_filter:
            sections = scoped(request, Section).filter(id=section_filter)
        else:
            sections = scoped(request, Section).filter(academic_year__is_current=True)
        sections = list(sections.select_related('grade', 'academic_year'))

        # One query for the students of all sections and one for their attendance
        students_by_section = {}
        for student in scoped(request, Student).filter(
            current_section__in=sections, status='active'
        ):
            students_by_section.setdefault(student.current_section_id, []).append(student)

        stats = {}
        month_days = attendance_modes.day_records(scoped(request, Attendance).filter(
            section__in=sections, date__gte=start_date, date__lt=end_date,
        ), getattr(request, 'organization', None))
        for d in month_days:
            key = (d['student_id'], d['section_id'])
            total, present, absent = stats.get(key, (0, 0, 0))
            stats[key] = (total + 1, present + (d['status'] == 'present'), absent + (d['status'] == 'absent'))

        data = []
        for section in sections:
            for student in students_by_section.get(section.id, []):
                total_days, present_days, absent_days = stats.get((student.id, section.id), (0, 0, 0))

                if total_days > 0:
                    data.append({
                        'student_name': student.full_name,
                        'admission_number': student.admission_number,
                        'section': str(section),
                        'total_days': total_days,
                        'present_days': present_days,
                        'absent_days': absent_days,
                        'attendance_percentage': round((present_days / total_days * 100), 2)
                    })

        # Additive: per-day breakdown, working days and best/worst day
        day_rows = {}
        for r in month_days:
            day = day_rows.setdefault(r['date'], {'present': 0, 'absent': 0, 'late': 0, 'excused': 0, 'partial': 0})
            if r['status'] in day:
                day[r['status']] += 1
        daily = []
        for d, c in sorted(day_rows.items()):
            total = sum(c.values())
            daily.append({
                'date': d.isoformat(), 'day': d.strftime('%a'), 'total': total, **c,
                'percentage': round((c['present'] + c['late']) / total * 100, 2) if total else 0,
            })
        best = max(daily, key=lambda x: x['percentage'], default=None)
        worst = min(daily, key=lambda x: x['percentage'], default=None)

        return Response({
            'month': month_str,
            'count': len(data),
            'results': data,
            'working_days': len(daily),
            'daily_breakdown': daily,
            'trends': {
                'best_day': best['date'] if best else '',
                'worst_day': worst['date'] if worst else '',
                'peak_attendance': best['percentage'] if best else 0,
                'lowest_attendance': worst['percentage'] if worst else 0,
            },
        })

    @action(detail=True, methods=['get'])
    def student_attendance(self, request, pk=None):
        """
        Individual student attendance history.
        Query params: start_date, end_date
        """
        try:
            student = scoped(request, Student).get(pk=pk)
        except Student.DoesNotExist:
            return Response(
                {'error': 'Student not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        queryset = scoped(request, Attendance).filter(student=student)

        # Date range filter
        start_date = request.query_params.get('start_date', None)
        end_date = request.query_params.get('end_date', None)

        if start_date:
            queryset = queryset.filter(date__gte=start_date)
        if end_date:
            queryset = queryset.filter(date__lte=end_date)

        data = []
        sections = {s.id: s for s in Section.objects.filter(
            id__in=queryset.values_list('section_id', flat=True).distinct())}
        for record in attendance_modes.day_objects(queryset, getattr(request, 'organization', None), newest_first=True):
            section = sections.get(record.section_id)
            data.append({
                'student_name': student.full_name,
                'admission_number': student.admission_number,
                'section': str(section) if section else 'N/A',
                'date': record.date,
                'status': record.status,
            })

        serializer = AttendanceReportSerializer(data, many=True)
        return Response({
            'student': student.full_name,
            'count': len(data),
            'results': serializer.data
        })

    @action(detail=False, methods=['get'])
    def low_attendance_alerts(self, request):
        """
        Students below attendance threshold.
        Query params: threshold (default from settings), academic_year
        """
        # Get threshold
        try:
            settings = scoped(request, AttendanceSettings).first()
            threshold = float(request.query_params.get('threshold', settings.low_attendance_threshold if settings else 75))
            if threshold != threshold or threshold in (float('inf'), float('-inf')):
                raise ValueError('not finite')
        except (ValueError, AttributeError):
            threshold = 75.0

        academic_year_id = request.query_params.get('academic_year', None)
        if academic_year_id:
            academic_year = scoped(request, AcademicYear).filter(id=academic_year_id).first()
        else:
            academic_year = scoped(request, AcademicYear).filter(is_current=True).first()

        if not academic_year:
            return Response({'error': 'No academic year found'}, status=status.HTTP_400_BAD_REQUEST)

        students = list(
            scoped(request, Student).filter(status='active', academic_year=academic_year)
            .select_related('current_section', 'current_section__grade', 'current_section__academic_year')
        )
        stats = _attendance_stats(request, students, academic_year=academic_year)

        parents = _primary_parents(students)
        low_attendance_students = []
        for student in students:
            total_days, present_days, absent_days = stats.get(student.id, (0, 0, 0))
            if total_days == 0:
                continue

            attendance_percentage = (present_days / total_days * 100)

            if attendance_percentage < threshold:
                low_attendance_students.append({
                    'student_id': str(student.id),
                    'parent_contact': _parent_contact(parents.get(student.id)),
                    'student_name': student.full_name,
                    'admission_number': student.admission_number,
                    'section': str(student.current_section) if student.current_section else 'N/A',
                    'total_days': total_days,
                    'present_days': present_days,
                    'absent_days': absent_days,
                    'attendance_percentage': round(attendance_percentage, 2)
                })

        return Response({
            'threshold': threshold,
            'count': len(low_attendance_students),
            'results': low_attendance_students
        })


class FeeReportViewSet(ReportsViewSet):
    required_feature = 'report_cards'
    """
    ViewSet for fee-related reports.
    """
    permission_classes = [IsSchoolAdmin]

    @action(detail=False, methods=['get'])
    def collection_summary(self, request):
        """
        Daily/monthly fee collection summary.
        Query params: start_date, end_date, period (daily/monthly)
        """
        start_date = request.query_params.get('start_date', None)
        end_date = request.query_params.get('end_date', None)

        if not start_date:
            start_date = timezone.now().date().replace(day=1).isoformat()
        if not end_date:
            end_date = timezone.now().date().isoformat()

        payments = scoped(request, FeePayment).filter(
            payment_date__gte=start_date,
            payment_date__lte=end_date,
        )

        total_collection = payments.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        payment_count = payments.count()

        # Group by payment method
        by_method = payments.values('payment_method').annotate(
            total=Sum('amount'),
            count=Count('id')
        )

        # Additive: category / grade breakdown of what is billed vs collected
        fees = scoped(request, StudentFee).exclude(status__in=['waived', 'cancelled'])

        def breakdown(field):
            out = []
            for r in fees.values(field).annotate(
                    expected=Sum('final_amount'), collected=Sum('paid_amount'),
                    students=Count('student', distinct=True)):
                expected = float(r['expected'] or 0)
                collected = float(r['collected'] or 0)
                out.append({
                    'name': r[field] or 'N/A', 'students': r['students'], 'expected': expected,
                    'collected': collected, 'pending': round(expected - collected, 2),
                    'percentage': round(collected / expected * 100, 2) if expected else 0,
                })
            return out

        return Response({
            'period': {
                'start_date': start_date,
                'end_date': end_date,
            },
            'summary': {
                'total_collection': float(total_collection),
                'payment_count': payment_count,
                'by_payment_method': list(by_method)
            },
            'category_breakdown': breakdown('fee_structure__fee_type__name'),
            'grade_breakdown': breakdown('fee_structure__grade__name'),
        })

    @action(detail=False, methods=['get'])
    def pending_fees(self, request):
        """
        List of pending fees by grade/section.
        Query params: section, grade, status
        """
        queryset = scoped(request, StudentFee).exclude(status__in=['paid', 'waived', 'cancelled'])

        section_filter = request.query_params.get('section', None)
        if section_filter:
            queryset = queryset.filter(student__current_section_id=section_filter)

        status_filter = request.query_params.get('status', None)
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        data = []
        for fee in queryset.select_related('student', 'student__current_section', 'fee_structure'):
            data.append({
                'student_id': str(fee.student_id),
                'student_name': fee.student.full_name,
                'admission_number': fee.student.admission_number,
                'section': str(fee.student.current_section) if fee.student.current_section else 'N/A',
                'fee_category': fee.fee_structure.fee_type.name,
                'base_amount': float(fee.amount),
                'discount_amount': float(fee.discount),
                'late_fee_amount': float(fee.late_fee_amount),
                'final_amount': float(fee.final_amount),
                'paid_amount': float(fee.paid_amount),
                'balance_due': float(fee.amount_due),
                'status': fee.status,
                'due_date': fee.due_date,
            })

        serializer = FeeReportSerializer(data, many=True)
        return Response({
            'count': len(data),
            'results': serializer.data
        })

    @action(detail=False, methods=['get'])
    def payment_history(self, request):
        """
        Payment records with filters.
        Query params: start_date, end_date, student, payment_method
        """
        queryset = scoped(request, FeePayment).all()

        start_date = request.query_params.get('start_date', None)
        end_date = request.query_params.get('end_date', None)
        student_id = request.query_params.get('student', None)
        payment_method = request.query_params.get('payment_method', None)

        if start_date:
            queryset = queryset.filter(payment_date__gte=start_date)
        if end_date:
            queryset = queryset.filter(payment_date__lte=end_date)
        if student_id:
            queryset = queryset.filter(student_fee__student_id=student_id)
        if payment_method:
            queryset = queryset.filter(payment_method=payment_method)

        data = []
        for payment in queryset.select_related('student_fee__student', 'student_fee__fee_structure'):
            data.append({
                'receipt_number': payment.receipt_number,
                'payment_date': payment.payment_date,
                'student_name': payment.student_fee.student.full_name,
                'admission_number': payment.student_fee.student.admission_number,
                'fee_category': payment.student_fee.fee_structure.fee_type.name,
                'amount': float(payment.amount),
                'payment_method': payment.payment_method,
                'transaction_id': payment.transaction_id,
            })

        return Response({
            'count': len(data),
            'results': data
        })

    @action(detail=False, methods=['get'])
    def defaulters_list(self, request):
        """
        Overdue fee list.
        Query params: days_overdue (minimum days overdue)
        """
        days_overdue = int(request.query_params.get('days_overdue', 0))

        overdue_date = timezone.now().date() - timedelta(days=days_overdue)

        queryset = scoped(request, StudentFee).filter(
            status__in=['pending', 'partial', 'overdue'],
            due_date__lte=overdue_date
        )

        data = []
        fees = list(queryset.select_related('student', 'student__current_section', 'fee_structure'))
        parents = _primary_parents([f.student for f in fees])
        for fee in fees:
            days_overdue_count = (timezone.now().date() - fee.due_date).days
            parent = parents.get(fee.student_id)

            data.append({
                'student_id': str(fee.student_id),
                'parent_name': _parent_name(parent),
                'parent_contact': _parent_contact(parent),
                'student_name': fee.student.full_name,
                'admission_number': fee.student.admission_number,
                'section': str(fee.student.current_section) if fee.student.current_section else 'N/A',
                'fee_category': fee.fee_structure.fee_type.name,
                'base_amount': float(fee.amount),
                'discount_amount': float(fee.discount),
                'late_fee_amount': float(fee.late_fee_amount),
                'final_amount': float(fee.final_amount),
                'paid_amount': float(fee.paid_amount),
                'balance_due': float(fee.amount_due),
                'status': fee.status,
                'due_date': fee.due_date,
                'days_overdue': days_overdue_count,
            })

        serializer = FeeReportSerializer(data, many=True)
        return Response({
            'count': len(data),
            'total_overdue_amount': sum(item['balance_due'] for item in data),
            'results': serializer.data
        })


class AcademicReportViewSet(ReportsViewSet):
    required_feature = 'report_cards'
    """
    ViewSet for academic performance reports.
    """
    permission_classes = [IsStaffOrAdmin]

    @action(detail=False, methods=['get'])
    def exam_results(self, request):
        """
        Results by exam/section.
        Query params: exam, section
        """
        exam_id = request.query_params.get('exam', None)
        section_id = request.query_params.get('section', None)

        if not exam_id:
            return Response(
                {'error': 'exam parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        queryset = scoped(request, StudentMark).filter(exam_id=exam_id)

        if section_id:
            queryset = queryset.filter(student__current_section_id=section_id)

        data = []
        for mark in queryset.select_related('student', 'student__current_section', 'exam', 'exam__subject', 'exam__exam_type'):
            data.append({
                'student_name': mark.student.full_name,
                'admission_number': mark.student.admission_number,
                'section': str(mark.student.current_section) if mark.student.current_section else 'N/A',
                'subject': mark.exam.subject.name,
                'exam_type': mark.exam.exam_type.name,
                'marks_obtained': float(mark.marks_obtained) if mark.marks_obtained and not mark.is_absent else None,
                'max_marks': float(mark.exam.max_marks),
                'percentage': float(mark.percentage) if mark.percentage else None,
                'grade': mark.grade,
                'is_absent': mark.is_absent,
            })

        # Competition rank by percentage (ties share a rank: 1, 2, 2, 4), within the
        # filtered result set (so a section filter ranks within that section).
        scored = sorted((d['percentage'] for d in data if d['percentage'] is not None), reverse=True)
        for d in data:
            d['rank'] = scored.index(d['percentage']) + 1 if d['percentage'] is not None else None

        serializer = AcademicReportSerializer(data, many=True)
        return Response({
            'count': len(data),
            'results': serializer.data
        })

    @action(detail=True, methods=['get'])
    def student_progress(self, request, pk=None):
        """
        Individual student progress report.
        """
        try:
            student = scoped(request, Student).get(pk=pk)
        except Student.DoesNotExist:
            return Response(
                {'error': 'Student not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Get all marks for the student
        marks = scoped(request, StudentMark).filter(
            student=student
        ).select_related('exam', 'exam__subject', 'exam__exam_type').order_by('-exam__exam_date')

        data = []
        for mark in marks:
            data.append({
                'student_name': student.full_name,
                'admission_number': student.admission_number,
                'section': str(student.current_section) if student.current_section else 'N/A',
                'subject': mark.exam.subject.name,
                'exam_type': mark.exam.exam_type.name,
                'marks_obtained': float(mark.marks_obtained) if mark.marks_obtained and not mark.is_absent else None,
                'max_marks': float(mark.exam.max_marks),
                'percentage': float(mark.percentage) if mark.percentage else None,
                'grade': mark.grade,
                'is_absent': mark.is_absent,
            })

        serializer = AcademicReportSerializer(data, many=True)
        return Response({
            'student': student.full_name,
            'count': len(data),
            'results': serializer.data
        })

    @action(detail=False, methods=['get'])
    def subject_analysis(self, request):
        """
        Subject-wise performance statistics.
        Query params: exam, section, subject
        """
        exam_id = request.query_params.get('exam', None)
        section_id = request.query_params.get('section', None)
        subject_id = request.query_params.get('subject', None)

        queryset = scoped(request, StudentMark).filter(is_absent=False)

        if exam_id:
            queryset = queryset.filter(exam_id=exam_id)
        if section_id:
            queryset = queryset.filter(student__current_section_id=section_id)
        if subject_id:
            queryset = queryset.filter(exam__subject_id=subject_id)

        # Published results only
        queryset = queryset.filter(exam__is_published=True)

        # Group by subject and calculate statistics
        stats = queryset.values('exam__subject__name').annotate(
            total_students=Count('id'),
            average_percentage=Avg('percentage'),
            highest_marks=Max('marks_obtained'),
            lowest_marks=Min('marks_obtained'),
        )

        scored = queryset.filter(percentage__isnull=False)
        passed_q = (Q(exam__passing_marks__isnull=False, marks_obtained__gte=F('exam__passing_marks'))
                    | Q(exam__passing_marks__isnull=True, percentage__gte=40))

        def r2(v):
            return round(float(v), 2) if v is not None else None

        trend = []
        for t in scored.values('exam_id', 'exam__name', 'exam__exam_date', 'exam__exam_type__name').annotate(
            n=Count('id'), avg_pct=Avg('percentage'), avg_marks=Avg('marks_obtained'),
            hi=Max('marks_obtained'), lo=Min('marks_obtained'), ok=Count('id', filter=passed_q),
        ).order_by('exam__exam_date', 'exam__name'):
            trend.append({
                'exam_id': str(t['exam_id']), 'exam_name': t['exam__name'],
                'exam_type': t['exam__exam_type__name'],
                'exam_date': t['exam__exam_date'].isoformat() if t['exam__exam_date'] else None,
                'total_students': t['n'], 'average_percentage': r2(t['avg_pct']),
                'average_marks': r2(t['avg_marks']), 'highest_marks': r2(t['hi']), 'lowest_marks': r2(t['lo']),
                'pass_percentage': round(t['ok'] / t['n'] * 100, 2) if t['n'] else 0,
            })

        per_student = list(scored.values('student_id').annotate(avg=Avg('percentage'), n=Count('id')))
        per_student.sort(key=lambda x: (-x['avg'], str(x['student_id'])))
        # top: best 10 students averaging >= 50%; weak: lowest 10 averaging below 50%
        # (needs_attention = below the 40% pass mark). The two lists never overlap.
        top_rows = [x for x in per_student if x['avg'] >= 50][:10]
        weak_rows = [x for x in reversed(per_student) if x['avg'] < 50][:10]
        students = {st.id: st for st in scoped(request, Student).filter(
            id__in={x['student_id'] for x in top_rows + weak_rows}).select_related('current_section__grade')}

        def performer(x, weak=False):
            st = students.get(x['student_id'])
            row = {
                'student_id': str(x['student_id']),
                'student_name': st.full_name if st else '',
                'admission_number': st.admission_number if st else '',
                'class_name': st.current_section.full_name if st and st.current_section else '',
                'average_percentage': r2(x['avg']),
                'exams_count': x['n'],
            }
            if weak:
                row['needs_attention'] = x['avg'] < 40
            return row

        grade_wise = []
        for g in scored.values('student__current_section__grade__number', 'student__current_section__grade__name').annotate(
            n=Count('student', distinct=True), avg=Avg('percentage'), results=Count('id'), ok=Count('id', filter=passed_q),
        ).order_by('student__current_section__grade__number'):
            grade_wise.append({
                'grade_name': g['student__current_section__grade__name'] or 'Unassigned',
                'student_count': g['n'], 'average_percentage': r2(g['avg']),
                'pass_percentage': round(g['ok'] / g['results'] * 100, 2) if g['results'] else 0,
            })

        letter_total = queryset.count()
        letters = [{
            'grade': d['grade'] or 'Ungraded', 'count': d['n'],
            'percentage': round(d['n'] / letter_total * 100, 2) if letter_total else 0,
        } for d in queryset.values('grade').annotate(n=Count('id')).order_by('grade')]

        years = sorted(set(queryset.values_list('exam__academic_year__name', flat=True)))
        return Response({
            'count': len(stats),
            'results': list(stats),
            'total_exams': len(trend),
            'academic_year': ', '.join(years),
            'exam_wise_trend': trend,
            'top_performers': [performer(x) for x in top_rows],
            'weak_performers': [performer(x, True) for x in weak_rows],
            'grade_wise_performance': grade_wise,
            'grade_distribution': letters,
        })

    @action(detail=False, methods=['get'])
    def grade_distribution(self, request):
        """
        Grade distribution chart data.
        Query params: exam, section
        """
        exam_id = request.query_params.get('exam', None)
        section_id = request.query_params.get('section', None)

        if not exam_id:
            return Response(
                {'error': 'exam parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        queryset = scoped(request, StudentMark).filter(exam_id=exam_id, is_absent=False)

        if section_id:
            queryset = queryset.filter(student__current_section_id=section_id)

        # Count by grade
        distribution = queryset.values('grade').annotate(count=Count('id')).order_by('-grade')

        return Response({
            'exam_id': exam_id,
            'total_students': queryset.count(),
            'distribution': list(distribution)
        })


class DashboardViewSet(ReportsViewSet):
    required_feature = 'report_cards'
    """
    ViewSet for dashboard statistics and quick insights.
    """
    permission_classes = [IsStaffOrAdmin]

    def get_permissions(self):
        if self.action in ('admin_dashboard', 'quick_stats', 'principal_today'):
            self.permission_classes = [IsSchoolAdmin]
        else:
            self.permission_classes = [IsStaffOrAdmin]
        return super().get_permissions()

    @action(detail=False, methods=['get'])
    def admin_dashboard(self, request):
        """
        Key metrics for admin dashboard.
        """
        # Get current academic year
        current_year = scoped(request, AcademicYear).filter(is_current=True).first()

        # Student statistics
        total_students = scoped(request, Student).count()
        active_students = scoped(request, Student).filter(status='active').count()

        # Staff statistics
        total_staff = scoped(request, UserProfile).filter(role='school_staff').count()

        # Section statistics
        total_sections = scoped(request, Section).filter(is_active=True).count()

        # Today's attendance
        today = timezone.now().date()
        today_attendance = scoped(request, Attendance).filter(date=today)
        today_days = attendance_modes.day_records(today_attendance, getattr(request, 'organization', None))
        if today_days:
            total_today = len(today_days)
            present_today = sum(1 for d in today_days if d['status'] == 'present')
            attendance_percentage = round((present_today / total_today * 100), 2) if total_today > 0 else 0
        else:
            attendance_percentage = None

        # Monthly fee collection
        month_start = timezone.now().date().replace(day=1)
        monthly_payments = scoped(request, FeePayment).filter(
            payment_date__gte=month_start,
        )
        monthly_collection = monthly_payments.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')

        # Pending fees
        pending_fees = scoped(request, StudentFee).exclude(status__in=['paid', 'waived', 'cancelled'])
        pending_amount = sum((fee.amount_due for fee in pending_fees), Decimal('0.00'))

        # Low attendance students
        if current_year:
            try:
                settings = scoped(request, AttendanceSettings).first()
                threshold = float(settings.low_attendance_threshold if settings else 75)
            except (ValueError, AttributeError):
                threshold = 75.0

            students = list(scoped(request, Student).filter(status='active', academic_year=current_year))
            stats = _attendance_stats(request, students, academic_year=current_year)
            low_attendance_count = 0

            for student in students:
                total_days, present_days, _absent = stats.get(student.id, (0, 0, 0))
                if total_days > 0:
                    if (present_days / total_days * 100) < threshold:
                        low_attendance_count += 1
        else:
            low_attendance_count = 0

        data = {
            'total_students': total_students,
            'active_students': active_students,
            'total_staff': total_staff,
            'total_sections': total_sections,
            'today_attendance_percentage': attendance_percentage,
            'monthly_fee_collection': float(monthly_collection),
            'pending_fee_amount': float(pending_amount),
            'low_attendance_students': low_attendance_count,
        }

        serializer = DashboardStatsSerializer(data)
        payload = dict(serializer.data)

        # Additive: today's present/absent/late, activity feed, upcoming events
        today_counts = dict(attendance_modes.count_statuses(today_days))
        payload.update({
            'academic_year': current_year.name if current_year else '',
            'today_present': today_counts.get('present', 0),
            'today_absent': today_counts.get('absent', 0),
            'today_late': today_counts.get('late', 0),
            'recent_activities': self._recent_activities(request),
            'upcoming_events': self._upcoming_events(request),
        })
        return Response(payload)

    @staticmethod
    def _recent_activities(request):
        items = []
        for st in scoped(request, Student).order_by('-created_at')[:5]:
            items.append({
                'id': f'admission-{st.id}', 'type': 'admission',
                'description': f'{st.full_name} admitted ({st.admission_number})',
                'timestamp': st.created_at, 'user_name': None,
            })
        payments = scoped(request, FeePayment).select_related(
            'student_fee__student', 'created_by').order_by('-created_at')[:5]
        for pay in payments:
            items.append({
                'id': f'payment-{pay.id}', 'type': 'payment',
                'description': f'Payment of {pay.amount} from {pay.student_fee.student.full_name}',
                'timestamp': pay.created_at,
                'user_name': (pay.created_by.full_name or pay.created_by.user.username) if pay.created_by else None,
            })
        items.sort(key=lambda i: i['timestamp'], reverse=True)
        return [{**i, 'timestamp': i['timestamp'].isoformat()} for i in items[:8]]

    @staticmethod
    def _upcoming_events(request):
        from hr.models import Holiday
        from communications.models import PTMEvent
        today = timezone.now().date()
        events = []
        for h in scope_by_organization(Holiday.objects.filter(date__gte=today), request)[:5]:
            events.append({'id': f'holiday-{h.id}', 'title': h.name, 'date': h.date.isoformat(), 'time': None,
                           'type': 'holiday', 'description': h.description})
        for e in scope_by_organization(PTMEvent.objects.filter(date__gte=today), request)[:5]:
            events.append({'id': f'ptm-{e.id}', 'title': e.name, 'date': e.date.isoformat(),
                           'time': e.start_time.strftime('%H:%M'), 'type': 'ptm', 'description': e.description})
        events.sort(key=lambda e: e['date'])
        return events[:8]

    @action(detail=False, methods=['get'])
    def principal_today(self, request):
        """One-screen "Today" for the principal: money, attendance, actions, week, engagement."""
        from . import principal_today
        return Response(principal_today.build(request, timezone.localdate()))

    @action(detail=False, methods=['get'])
    def teacher_dashboard(self, request):
        """
        Dashboard for teachers with their classes and pending tasks.
        """
        user_profile = scoped(request, UserProfile).filter(user=request.user).first()

        if not user_profile:
            return Response(
                {'error': 'User profile not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Sections where the user is class teacher or teaches a subject
        class_teacher_sections = scoped(request, Section).filter(class_teacher=user_profile, is_active=True)
        all_sections = scoped(request, Section).filter(
            Q(class_teacher=user_profile)
            | Q(subject_teacher_assignments__teacher=user_profile, subject_teacher_assignments__is_active=True),
            is_active=True,
        ).distinct()
        class_teacher_ids = set(class_teacher_sections.values_list('id', flat=True))

        from . import teacher_dashboard as td
        today = timezone.localdate()
        from hr.models import EmployeeProfile
        employee = scope_by_organization(
            EmployeeProfile.objects.filter(user=request.user), request).first()
        template = td.default_template(request)
        pairs = td.teacher_pairs(request, user_profile, employee, template)
        schedule = td.todays_schedule(request, employee, template, today)
        exam_rows = td._exam_rows(request, pairs, today)
        upcoming_exams, recent_exams = td.exam_lists(exam_rows, today)

        section_list = list(all_sections.select_related('grade'))
        attendance = td.attendance_by_section(request, [s.id for s in section_list], today)
        subjects_by_section = {}
        for (sec_id, _sub_id), (_sec, subject) in pairs.items():
            subjects_by_section.setdefault(sec_id, []).append(subject)

        sections_data = []
        assignments = []
        for section in section_list:
            subjects = sorted(subjects_by_section.get(section.id, []), key=lambda x: x.name)
            strength = section.current_strength
            sections_data.append({
                'id': str(section.id),
                'name': section.full_name,
                'grade': str(section.grade),
                'total_students': strength,
                'is_class_teacher': section.id in class_teacher_ids,
                'subject_names': [x.name for x in subjects],
            })
            # One row per (section, subject); a class-teacher-only section has an empty subject
            for subject in subjects or [None]:
                assignments.append({
                    'section_id': str(section.id),
                    'class_name': section.full_name,
                    'subject_id': str(subject.id) if subject else None,
                    'subject_name': subject.name if subject else '',
                    'total_students': strength,
                    'is_class_teacher': section.id in class_teacher_ids,
                    'average_attendance': attendance.get(section.id),
                })

        return Response({
            'teacher_id': str(employee.id) if employee else None,
            'teacher_name': user_profile.full_name,
            'date': today.isoformat(),
            'sections': sections_data,
            'total_sections': len(sections_data),
            'assignments': assignments,
            'schedule': schedule,
            'tasks': td.pending_tasks(request, employee, schedule, exam_rows, today),
            'upcoming_exams': upcoming_exams,
            'recent_exams': recent_exams,
            'performance_summary': td.performance_summary(request, pairs, exam_rows),
        })

    @action(detail=False, methods=['get'])
    def quick_stats(self, request):
        """
        Real-time summary statistics.
        """
        # Real-time counts
        data = {
            'total_students': scoped(request, Student).filter(status='active').count(),
            'total_sections': scoped(request, Section).filter(is_active=True).count(),
            'total_staff': scoped(request, UserProfile).filter(role='school_staff').count(),
            'pending_fees_count': scoped(request, StudentFee).exclude(
                status__in=['paid', 'waived', 'cancelled']
            ).count(),
        }

        return Response(data)


# =============================================================================
# REPORT CARD VIEWSETS (FR86-FR99)
# =============================================================================

class ReportCardTemplateViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'report_cards'
    """
    ViewSet for managing report card templates.
    FR95: School Admin can customize report card template/layout
    """
    queryset = ReportCardTemplate.all_objects.all()
    serializer_class = ReportCardTemplateSerializer
    permission_classes = [IsStaffOrAdmin]

    def get_permissions(self):
        write = self.action in ('create', 'update', 'partial_update', 'destroy')
        self.permission_classes = [IsSchoolAdmin] if write else [IsStaffOrAdmin]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by active status
        is_active = self.request.query_params.get('is_active', None)
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset.order_by('-is_default', 'name')


class ReportCardViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'report_cards'
    """
    ViewSet for managing report cards.
    FR86-FR94: Report card generation and management
    """
    tenant_lookup = 'student__organization'
    queryset = ReportCard.objects.all()
    serializer_class = ReportCardSerializer
    permission_classes = [IsStaffOrAdmin]

    def get_permissions(self):
        if self.action in ('list', 'retrieve', 'download', 'student_trend'):
            self.permission_classes = [IsSchoolUser]
        elif self.action in ('create', 'update', 'partial_update', 'destroy'):
            self.permission_classes = [IsSchoolAdmin]
        else:  # generate, generate_bulk, publish, unpublish, class_performance
            self.permission_classes = [IsStaffOrAdmin]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()

        # Parents / students only see their own child's / their own PUBLISHED report cards
        user_profile = getattr(self.request.user, 'profile', None)
        role = user_profile.role if user_profile else None
        if role == 'parent':
            parent = getattr(user_profile, 'parent_record', None)
            if parent:
                from academics.models_safety import students_of_parent_profile
                child_ids = students_of_parent_profile(user_profile).values_list('id', flat=True)
                queryset = queryset.filter(student_id__in=child_ids, is_published=True)
            else:
                return queryset.none()
        elif role == 'student':
            own = getattr(user_profile, 'student_record', None)
            if own is None:
                return queryset.none()
            queryset = queryset.filter(student_id=own.id, is_published=True)

        # Filter by student
        student_id = self.request.query_params.get('student', None)
        if student_id:
            queryset = queryset.filter(student_id=student_id)

        # Filter by academic year
        academic_year = self.request.query_params.get('academic_year', None)
        if academic_year:
            queryset = queryset.filter(academic_year_id=academic_year)

        # Filter by section
        section = self.request.query_params.get('section', None)
        if section:
            queryset = queryset.filter(section_id=section)

        # Filter by term
        term = self.request.query_params.get('term', None)
        if term:
            queryset = queryset.filter(term=term)

        # Filter by published status
        is_published = self.request.query_params.get('is_published', None)
        if is_published is not None:
            queryset = queryset.filter(is_published=is_published.lower() == 'true')

        return queryset.select_related(
            'student', 'academic_year', 'section', 'template', 'generated_by'
        ).prefetch_related('exam_types')

    def get_serializer_class(self):
        """Use detailed serializer for retrieve action."""
        if self.action == 'retrieve':
            return ReportCardDetailSerializer
        return ReportCardSerializer

    @action(detail=False, methods=['get'], url_path='exam-types')
    def exam_types(self, request):
        """
        GET /reports/report-cards/exam-types/?section_id=<id>[&academic_year_id=<id>]

        The exam types a report card for this section can be built from: every active exam type that has at least one
        exam applying to the section (its own exams, its class's exams and school-wide exams: the same rule the report
        card itself uses), with how many exams that is and how many are published. Published is shown, not required:
        the office may prepare report cards before the results go out.
        """
        from django.core.exceptions import ValidationError as DjangoValidationError
        from academics.models import ExamType
        from .exam_scope import exams_for_section
        section_id = request.query_params.get('section_id')
        if not section_id:
            return Response({'error': 'section_id is required'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            section = scoped(request, Section).select_related('grade', 'academic_year').get(id=section_id)
        except (Section.DoesNotExist, ValueError, DjangoValidationError):
            return Response({'error': 'Section not found'}, status=status.HTTP_404_NOT_FOUND)
        year_id = request.query_params.get('academic_year_id')
        if year_id:
            try:
                academic_year = scoped(request, AcademicYear).get(id=year_id)
            except (AcademicYear.DoesNotExist, ValueError, DjangoValidationError):
                return Response({'error': 'Academic year not found'}, status=status.HTTP_404_NOT_FOUND)
        else:
            academic_year = section.academic_year
        types = scoped(request, ExamType).filter(is_active=True)
        exams = exams_for_section(academic_year, types, section).filter(is_active=True)
        counts = {}
        for exam in exams.values('exam_type_id', 'is_published'):
            row = counts.setdefault(exam['exam_type_id'], [0, 0])
            row[0] += 1
            row[1] += 1 if exam['is_published'] else 0
        out = [{'id': str(t.id), 'name': t.name, 'code': t.code, 'exams': counts[t.id][0], 'published': counts[t.id][1]}
               for t in types.order_by('display_order', 'name') if t.id in counts]
        return Response({'section': str(section.id), 'academic_year': str(academic_year.id), 'results': out})

    @action(detail=False, methods=['post'], url_path='generate')
    def generate_report_card(self, request):
        """
        Generate report card for individual student or entire class.
        FR86: School Admin can generate report cards for individual students
        FR87: School Admin can generate report cards in bulk for entire class
        """
        serializer = ReportCardGenerateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data
        academic_year = get_object_or_404(scoped(request, AcademicYear), id=data['academic_year_id'])
        exam_type_ids = data['exam_type_ids']
        term = data['term']
        template_id = data.get('template_id')
        class_teacher_remarks = data.get('class_teacher_remarks', '')
        principal_remarks = data.get('principal_remarks', '')
        publish = data.get('publish', False)

        # Get template
        if template_id:
            template = get_object_or_404(scoped(request, ReportCardTemplate), id=template_id)
        else:
            template = default_template(request)

        # Get exam types
        from academics.models import ExamType
        exam_types = scoped(request, ExamType).filter(id__in=exam_type_ids)

        if exam_types.count() != len(exam_type_ids):
            return Response(
                {'error': 'One or more exam types not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Generate for individual student or entire section
        if data.get('student_id'):
            # Individual student
            student = get_object_or_404(scoped(request, Student), id=data['student_id'])
            report_cards = self._generate_for_student(
                student, academic_year, exam_types, term, template,
                class_teacher_remarks, principal_remarks, publish, request.user
            )
        elif data.get('section_id'):
            # Bulk generation for section
            section = get_object_or_404(scoped(request, Section), id=data['section_id'])
            students = scoped(request, Student).filter(
                current_section=section,
                status='active'
            ).select_related('current_section', 'current_section__grade')
            report_cards = []
            for student in students:
                rc = self._generate_for_student(
                    student, academic_year, exam_types, term, template,
                    class_teacher_remarks, principal_remarks, publish, request.user
                )
                if rc:
                    report_cards.extend(rc)
        else:
            return Response(
                {'error': 'Either student_id or section_id must be provided'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Serialize and return
        serializer = ReportCardSerializer(report_cards, many=True, context={'request': request})
        return Response({
            'count': len(report_cards),
            'report_cards': serializer.data
        }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'], url_path='generate-bulk')
    def generate_bulk(self, request):
        """
        Generate report cards for an entire section and return them as ONE
        combined, downloadable PDF (one student per page via PageBreak) -
        for print-ready, section-wide distribution in a single file.
        """
        section_id = request.data.get('section_id')
        academic_year_id = request.data.get('academic_year_id')
        term = request.data.get('term')
        exam_type_ids = request.data.get('exam_type_ids')

        if not section_id:
            return Response({'error': 'section_id is required'}, status=status.HTTP_400_BAD_REQUEST)
        if not academic_year_id or not term or not exam_type_ids:
            return Response(
                {'error': 'academic_year_id, term, and exam_type_ids are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            section = scoped(request, Section).get(id=section_id)
            academic_year = scoped(request, AcademicYear).get(id=academic_year_id)
        except Section.DoesNotExist:
            return Response({'error': 'Section not found'}, status=status.HTTP_404_NOT_FOUND)
        except AcademicYear.DoesNotExist:
            return Response({'error': 'Academic year not found'}, status=status.HTTP_404_NOT_FOUND)

        from academics.models import ExamType
        exam_types = scoped(request, ExamType).filter(id__in=exam_type_ids)
        if exam_types.count() != len(exam_type_ids):
            return Response({'error': 'One or more exam types not found'}, status=status.HTTP_404_NOT_FOUND)

        template_id = request.data.get('template_id')
        if template_id:
            template = get_object_or_404(scoped(request, ReportCardTemplate), id=template_id)
        else:
            template = default_template(request)

        students = scoped(request, Student).filter(
            current_section=section, status='active'
        ).select_related('current_section', 'current_section__grade').order_by('roll_number', 'first_name')

        if not students.exists():
            return Response(
                {'error': 'No active students found in this section'},
                status=status.HTTP_404_NOT_FOUND
            )

        class_teacher_remarks = request.data.get('class_teacher_remarks', '')
        principal_remarks = request.data.get('principal_remarks', '')

        report_cards = []
        for student in students:
            rc = self._generate_for_student(
                student, academic_year, exam_types, term, template,
                class_teacher_remarks, principal_remarks, False, request.user
            )
            if rc:
                report_cards.extend(rc)

        if not report_cards:
            return Response(
                {'error': 'Failed to generate report cards for this section'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        from kaksha import pdf_watermark
        from .pdf_generator import generate_combined_pdf
        pdf_content = pdf_watermark.apply(generate_combined_pdf(
            report_cards, template, request.data.get('board'), request.data.get('language')),
            pdf_watermark.requested(request))

        filename = f"report_cards_{section.full_name}_{term}.pdf".replace(' ', '_').replace('/', '_')
        response = HttpResponse(pdf_content, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response

    @action(detail=True, methods=['get'])
    def download(self, request, pk=None):
        """
        Download a single report card's PDF, generating it on the fly if it
        hasn't been generated yet (mirrors student_certificates' download
        pattern).
        """
        report_card = self.get_object()

        # ?board=cbse|icse|state|generic and/or ?language=en|en_hi render a one-off
        # copy in that layout (not cached on the report card).
        board = request.query_params.get('board')
        language = request.query_params.get('language')
        if board or language:
            from .pdf_generator import ReportCardPDFGenerator
            rendered = ReportCardPDFGenerator(report_card, report_card.template, board, language).generate()
            filename = f"report_card_{report_card.student.admission_number}_{report_card.term}.pdf".replace(
                ' ', '_'
            ).replace('/', '_')
            from kaksha import pdf_watermark
            response = HttpResponse(pdf_watermark.apply(rendered.read(), pdf_watermark.requested(request)),
                                    content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response

        # The cached copy is only valid for the board/language it was rendered
        # in; the tag is part of the stored file name so a settings change
        # (board or language) triggers a fresh render.
        # The school's logo/signature version is part of the key too, so a new logo or
        # signature never serves a stale PDF.
        from .pdf_generator import ReportCardPDFGenerator, branding_tag, resolve_board_language
        eff_board, eff_lang = resolve_board_language(report_card)
        tag = f'_{eff_board}_{eff_lang}.pdf'
        version = f'_b{branding_tag(report_card)}'
        cached = report_card.pdf_file.name if report_card.pdf_file else ''
        if not cached or not cached.endswith(tag) or f'{version}_' not in cached:
            generator = ReportCardPDFGenerator(report_card, report_card.template, eff_board, eff_lang)
            rendered = generator.generate()
            from django.core.files.base import ContentFile
            report_card.pdf_file.save(f'report_card_{report_card.id}{version}{tag}', ContentFile(rendered.read()), save=True)

        report_card.pdf_file.open('rb')
        try:
            pdf_bytes = report_card.pdf_file.read()
        finally:
            report_card.pdf_file.close()

        filename = f"report_card_{report_card.student.admission_number}_{report_card.term}.pdf".replace(
            ' ', '_'
        ).replace('/', '_')
        from kaksha import pdf_watermark
        response = HttpResponse(pdf_watermark.apply(pdf_bytes, pdf_watermark.requested(request)),
                                content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response

    def _generate_for_student(self, student, academic_year, exam_types, term, template,
                              class_teacher_remarks, principal_remarks, publish, user):
        """Generate report card for a single student."""
        from .pdf_generator import ReportCardPDFGenerator

        # Check if report card already exists
        existing = ReportCard.objects.filter(
            student=student,
            academic_year=academic_year,
            term=term
        ).first()

        if existing:
            # Update existing
            report_card = existing
        else:
            # Create new
            report_card = ReportCard(
                student=student,
                academic_year=academic_year,
                section=student.current_section,
                term=term,
                template=template,
                generated_by=user
            )

        # Calculate attendance
        attendance_data = self._calculate_attendance(student, academic_year, term)
        report_card.attendance_percentage = attendance_data['percentage']
        report_card.days_present = attendance_data['days_present']
        report_card.total_days = attendance_data['total_days']

        # Calculate marks summary
        marks_summary = self._calculate_marks_summary(student, academic_year, exam_types)
        report_card.total_marks = marks_summary['total_obtained']
        report_card.max_marks = marks_summary['total_max']
        report_card.percentage = marks_summary['percentage']
        report_card.overall_grade = marks_summary['grade']

        # Set remarks
        report_card.class_teacher_remarks = class_teacher_remarks
        report_card.principal_remarks = principal_remarks

        # Save to get ID
        report_card.save()

        # Add exam types
        report_card.exam_types.set(exam_types)

        # Generate PDF
        try:
            pdf_generator = ReportCardPDFGenerator(report_card, template)
            pdf_content = pdf_generator.generate()
            report_card.pdf_file = pdf_content
            report_card.save()
        except Exception as e:
            # Log error but don't fail the whole operation
            logger.exception("Report card PDF generation failed")

        # Publish if requested
        if publish:
            report_card.publish()

        return [report_card]

    def _calculate_attendance(self, student, academic_year, term):
        """Calculate attendance for the term."""
        # For simplicity, calculate for entire academic year
        # In production, you'd filter by term dates
        attendance_records = Attendance.objects.filter(
            student=student,
            academic_year=academic_year
        )

        days = attendance_modes.day_records(attendance_records, student.organization)
        total_days = len(days)
        present_days = sum(1 for d in days if d['status'] == 'present')

        percentage = Decimal('0.00')
        if total_days > 0:
            percentage = (Decimal(present_days) / Decimal(total_days)) * Decimal('100.00')

        return {
            'total_days': total_days,
            'days_present': present_days,
            'percentage': percentage
        }

    def _calculate_marks_summary(self, student, academic_year, exam_types):
        """Calculate total marks and percentage."""
        from academics.models import StudentMark, Exam

        from .exam_scope import exams_for_section
        exams = list(exams_for_section(academic_year, exam_types, student.current_section))

        total_obtained = Decimal('0.00')
        total_max = Decimal('0.00')
        all_marks = []

        # One query for all of the student's marks instead of one per exam
        marks_by_exam = {
            m.exam_id: m for m in StudentMark.objects.filter(student=student, exam__in=exams)
        }

        for exam in exams:
            mark = marks_by_exam.get(exam.id)
            if mark is not None:
                if not mark.is_absent and mark.marks_obtained is not None:
                    total_obtained += mark.marks_obtained
                    total_max += exam.max_marks
                    all_marks.append(mark)
            else:
                # Student hasn't been evaluated for this exam
                total_max += exam.max_marks

        percentage = Decimal('0.00')
        if total_max > 0:
            percentage = (total_obtained / total_max) * Decimal('100.00')

        # Calculate overall grade
        grade = ''
        if percentage >= 90:
            grade = 'A+'
        elif percentage >= 80:
            grade = 'A'
        elif percentage >= 70:
            grade = 'B+'
        elif percentage >= 60:
            grade = 'B'
        elif percentage >= 50:
            grade = 'C'
        elif percentage >= 40:
            grade = 'D'
        else:
            grade = 'F'

        return {
            'total_obtained': total_obtained,
            'total_max': total_max,
            'percentage': percentage,
            'grade': grade
        }

    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        """Publish report card to parents (FR93)."""
        report_card = self.get_object()
        report_card.publish()
        return Response({'status': 'published'})

    @action(detail=True, methods=['post'])
    def unpublish(self, request, pk=None):
        """Unpublish report card."""
        report_card = self.get_object()
        report_card.unpublish()
        return Response({'status': 'unpublished'})

    @action(detail=False, methods=['get'], url_path='class-performance')
    def class_performance(self, request):
        """
        Get class performance analytics.
        FR96: Analytics - class performance
        """
        section_id = request.query_params.get('section')
        academic_year_id = request.query_params.get('academic_year')
        term = request.query_params.get('term')

        if not section_id or not academic_year_id or not term:
            return Response(
                {'error': 'section, academic_year, and term parameters are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        section = get_object_or_404(scoped(request, Section), id=section_id)
        report_cards = scoped(request, ReportCard).filter(
            section=section,
            academic_year_id=academic_year_id,
            term=term
        )

        if not report_cards.exists():
            return Response({
                'section_id': section_id,
                'section_name': section.full_name,
                'message': 'No report cards found for this section and term'
            })

        # Calculate statistics
        total_students = report_cards.count()
        percentages = [rc.percentage for rc in report_cards if rc.percentage is not None]

        avg_percentage = sum(percentages) / len(percentages) if percentages else Decimal('0.00')
        pass_count = sum(1 for p in percentages if p >= 40)
        fail_count = total_students - pass_count

        data = {
            'section_id': str(section.id),
            'section_name': section.full_name,
            'total_students': total_students,
            'average_percentage': round(avg_percentage, 2),
            'pass_count': pass_count,
            'fail_count': fail_count,
            'pass_percentage': round((pass_count / total_students) * 100, 2) if total_students > 0 else 0,
            'highest_percentage': round(max(percentages), 2) if percentages else 0,
            'lowest_percentage': round(min(percentages), 2) if percentages else 0,
            'subject_wise_average': {}  # Could be expanded
        }

        serializer = ClassPerformanceSerializer(data)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='student-trend')
    def student_trend(self, request):
        """
        Get student performance trends across terms.
        FR97: Analytics - student trends
        """
        student_id = request.query_params.get('student')
        academic_year_id = request.query_params.get('academic_year')

        if not student_id:
            return Response(
                {'error': 'student parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        student = get_object_or_404(scoped(request, Student), id=student_id)

        # Parents/students may only see their own child's / their own trend
        role = get_role(request.user)
        profile = getattr(request.user, 'profile', None)
        if role == 'parent':
            record = getattr(profile, 'parent_record', None)
            from academics.models_safety import students_of_parent_profile
            if record is None or not students_of_parent_profile(profile).filter(id=student.id).exists():
                return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        elif role == 'student':
            own = getattr(profile, 'student_record', None)
            if own is None or own.id != student.id:
                return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)

        # Get all report cards for student
        queryset = scoped(request, ReportCard).filter(student=student)
        if academic_year_id:
            queryset = queryset.filter(academic_year_id=academic_year_id)

        report_cards = queryset.order_by('academic_year__start_date', 'term')

        trend_data = []
        for rc in report_cards:
            trend_data.append({
                'term': rc.term,
                'academic_year': rc.academic_year.name,
                'percentage': float(rc.percentage) if rc.percentage else None,
                'grade': rc.overall_grade,
                'rank': rc.class_rank,
                'attendance_percentage': float(rc.attendance_percentage) if rc.attendance_percentage else None
            })

        data = {
            'student_id': str(student.id),
            'student_name': student.full_name,
            'admission_number': student.admission_number,
            'trend_data': trend_data
        }

        serializer = StudentTrendSerializer(data)
        return Response(serializer.data)
