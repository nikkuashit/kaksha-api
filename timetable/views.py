"""
Views for Timetable App
"""

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q, Prefetch
from django.http import Http404
from datetime import datetime

from accounts.permissions import IsSchoolAdmin, IsStaffOrAdmin
from tenants.mixins import (
    TenantScopedViewSetMixin, scope_by_organization, ensure_same_organization,
)

from .models import Period, TimetableTemplate, TimetableEntry, SubstitutionEntry
from .serializers import (
    PeriodSerializer, TimetableTemplateSerializer, TimetableEntrySerializer,
    SubstitutionEntrySerializer, WeeklyTimetableSerializer, TeacherScheduleSerializer,
    SectionWeeklyTimetableSerializer, BulkTimetableEntrySerializer
)
from academics.models import Section, Student
from hr.models import EmployeeProfile


def _get_scoped(request, queryset, lookup, pk):
    """get_object_or_404 within the request's school (bad ids are 404 too)."""
    try:
        obj = scope_by_organization(queryset, request, lookup).filter(pk=pk).first()
    except (DjangoValidationError, ValueError):
        obj = None
    if obj is None:
        raise Http404
    return obj


class TimetableAccessMixin(TenantScopedViewSetMixin):
    """
    School scoping + role rules shared by the timetable viewsets: everyone
    signed in may read, `write_actions` need `write_permission` (admins by
    default, as the docstrings promise), and `filterset_fields` really filter
    (django-filter isn't installed, so DRF ignored them).
    """
    write_actions = ('create', 'update', 'partial_update', 'destroy')
    write_permission = IsSchoolAdmin

    def get_permissions(self):
        self.permission_classes = (
            [self.write_permission] if self.action in self.write_actions else [IsAuthenticated]
        )
        return super().get_permissions()

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if self.action not in ('list',):
            return queryset
        for field in getattr(self, 'filterset_fields', []):
            value = self.request.query_params.get(field)
            if value in (None, ''):
                continue
            if field.startswith('is_'):
                value = value.lower() in ('1', 'true', 'yes')
            try:
                queryset = queryset.filter(**{field: value})
            except (DjangoValidationError, ValueError):
                return queryset.none()
        return queryset


class PeriodViewSet(TimetableAccessMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing periods (class periods, breaks, lunch, assembly).

    list: Get all periods
    create: Create a new period (admin only)
    retrieve: Get a specific period
    update: Update a period (admin only)
    partial_update: Partially update a period (admin only)
    destroy: Delete a period (admin only)
    """
    # all_objects: a class-level scoped-manager queryset would freeze the school of the first request
    queryset = Period.all_objects.all()
    serializer_class = PeriodSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ['period_type', 'is_active']
    search_fields = ['name']
    ordering_fields = ['display_order', 'start_time', 'name']
    ordering = ['display_order', 'start_time']
    tenant_lookup = 'organization'


class TimetableTemplateViewSet(TimetableAccessMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing timetable templates.

    list: Get all timetable templates
    create: Create a new template (admin only)
    retrieve: Get a specific template with nested periods
    update: Update a template (admin only)
    partial_update: Partially update a template (admin only)
    destroy: Delete a template (admin only)
    set_default: Set a template as default for its academic year
    """
    queryset = TimetableTemplate.objects.select_related('academic_year').prefetch_related('periods')
    serializer_class = TimetableTemplateSerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ['academic_year', 'is_default', 'is_active']
    search_fields = ['name']
    ordering_fields = ['name', 'created_at']
    ordering = ['-academic_year__start_date', '-is_default', 'name']
    tenant_lookup = 'academic_year__organization'
    write_actions = TimetableAccessMixin.write_actions + ('set_default',)

    @action(detail=True, methods=['post'])
    def set_default(self, request, pk=None):
        """
        Set this template as the default for its academic year.
        All other templates for the same academic year will be marked as non-default.
        """
        template = self.get_object()
        template.is_default = True
        template.save()

        serializer = self.get_serializer(template)
        return Response(serializer.data)


class TimetableEntryViewSet(TimetableAccessMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing timetable entries.

    list: Get all timetable entries
    create: Create a new entry (admin only)
    retrieve: Get a specific entry
    update: Update an entry (admin only)
    partial_update: Partially update an entry (admin only)
    destroy: Delete an entry (admin only)
    bulk_create: Create multiple entries at once
    section_timetable: Get timetable for a specific section
    teacher_schedule: Get schedule for a specific teacher
    section_weekly: Get complete weekly timetable for a section
    """
    queryset = TimetableEntry.objects.select_related(
        'template', 'section', 'subject', 'teacher', 'period'
    ).all()
    serializer_class = TimetableEntrySerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ['template', 'section', 'subject', 'teacher', 'day_of_week', 'is_active']
    search_fields = ['section__name', 'subject__name', 'teacher__user__first_name', 'teacher__user__last_name']
    ordering_fields = ['day_of_week', 'period__display_order']
    ordering = ['day_of_week', 'period__display_order']
    tenant_lookup = 'template__academic_year__organization'
    write_actions = TimetableAccessMixin.write_actions + ('bulk_create',)

    @action(detail=False, methods=['post'])
    def bulk_create(self, request):
        """
        Create multiple timetable entries at once.

        Expected payload:
        {
            "entries": [
                {
                    "template": "uuid",
                    "section": "uuid",
                    "subject": "uuid",
                    "teacher": "uuid",
                    "period": "uuid",
                    "day_of_week": 0,
                    "room": "101"
                },
                ...
            ]
        }
        """
        serializer = BulkTimetableEntrySerializer(data=request.data, context=self.get_serializer_context())
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    result = serializer.save()
            except IntegrityError:
                return Response(
                    {'error': 'One of the entries conflicts with an existing timetable slot; nothing was saved.'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            output_serializer = TimetableEntrySerializer(result['entries'], many=True)
            return Response(output_serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get'])
    def section_timetable(self, request):
        """
        Get timetable entries for a specific section.

        Query parameters:
        - section: Section UUID (required)
        - template: Template UUID (optional, uses default if not provided)
        - day_of_week: Filter by specific day (optional)
        """
        section_id = request.query_params.get('section')
        template_id = request.query_params.get('template')
        day_of_week = request.query_params.get('day_of_week')

        if not section_id:
            return Response(
                {'error': 'section parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        section = _get_scoped(request, Section.objects.all(), 'academic_year__organization', section_id)

        # Get template
        if template_id:
            template = _get_scoped(request, TimetableTemplate.objects.all(), 'academic_year__organization', template_id)
        else:
            # Use default template for section's academic year
            template = TimetableTemplate.objects.filter(
                academic_year=section.academic_year,
                is_default=True,
                is_active=True
            ).first()

            if not template:
                return Response(
                    {'error': 'No default template found for this academic year'},
                    status=status.HTTP_404_NOT_FOUND
                )

        # Build queryset
        queryset = self.get_queryset().filter(
            template=template,
            section=section,
            is_active=True
        )

        if day_of_week is not None:
            try:
                queryset = queryset.filter(day_of_week=int(day_of_week))
            except ValueError:
                return Response({'error': 'day_of_week must be a number 0-6'},
                                status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def teacher_schedule(self, request):
        """
        Get weekly schedule for a specific teacher.

        Query parameters:
        - teacher: Teacher UUID (required)
        - template: Template UUID (optional, uses default if not provided)
        """
        teacher_id = request.query_params.get('teacher')
        template_id = request.query_params.get('template')

        if not teacher_id:
            return Response(
                {'error': 'teacher parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        teacher = _get_scoped(request, EmployeeProfile.objects.all(), 'user__organization', teacher_id)

        # Get template
        if template_id:
            template = _get_scoped(request, TimetableTemplate.objects.all(), 'academic_year__organization', template_id)
        else:
            # Use default template (get the most recent default)
            template = scope_by_organization(TimetableTemplate.objects.filter(
                is_default=True,
                is_active=True
            ), request, 'academic_year__organization').order_by('-academic_year__start_date').first()

            if not template:
                return Response(
                    {'error': 'No default template found'},
                    status=status.HTTP_404_NOT_FOUND
                )

        # Get all entries for this teacher
        entries = self.get_queryset().filter(
            template=template,
            teacher=teacher,
            is_active=True
        ).order_by('day_of_week', 'period__display_order')

        # Group by day
        schedule = []
        for day in range(7):  # 0-6 (Monday-Sunday)
            day_entries = entries.filter(day_of_week=day)
            if day_entries.exists():
                schedule.append({
                    'day': day,
                    'day_name': dict(TimetableEntry.DAY_OF_WEEK_CHOICES)[day],
                    'entries': TimetableEntrySerializer(day_entries, many=True).data
                })

        result = {
            'teacher_id': str(teacher.id),
            'teacher_name': teacher.full_name,
            'schedule': schedule,
            'total_periods': entries.count()
        }

        serializer = TeacherScheduleSerializer(result)
        return Response(serializer.data)

    def _weekly_payload(self, template, section):
        """Weekly grid (days x periods) of `section` in `template`."""
        # Get all periods in the template
        periods = template.periods.filter(is_active=True).order_by('display_order', 'start_time')

        # Get all entries for this section
        entries = self.get_queryset().filter(
            template=template,
            section=section,
            is_active=True
        ).order_by('day_of_week', 'period__display_order')

        # Build weekly grid
        days = []
        for day in range(7):  # 0-6 (Monday-Sunday)
            day_entries = entries.filter(day_of_week=day)
            if day_entries.exists():
                # Build period map for this day
                period_map = {}
                for entry in day_entries:
                    period_map[str(entry.period.id)] = TimetableEntrySerializer(entry).data

                days.append({
                    'day': day,
                    'day_name': dict(TimetableEntry.DAY_OF_WEEK_CHOICES)[day],
                    'periods': period_map
                })

        result = {
            'section_id': str(section.id),
            'section_name': section.full_name,
            'academic_year': section.academic_year.name,
            'template_name': template.name,
            'days': days,
            'periods': PeriodSerializer(periods, many=True).data
        }

        return SectionWeeklyTimetableSerializer(result).data

    @action(detail=False, methods=['get'])
    def section_weekly(self, request):
        """
        Get complete weekly timetable for a section in a grid format.

        Query parameters:
        - section: Section UUID (required)
        - template: Template UUID (optional, uses default if not provided)
        """
        section_id = request.query_params.get('section')
        template_id = request.query_params.get('template')

        if not section_id:
            return Response(
                {'error': 'section parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        section = _get_scoped(request, Section.objects.all(), 'academic_year__organization', section_id)

        # Get template
        if template_id:
            template = _get_scoped(request, TimetableTemplate.objects.all(), 'academic_year__organization', template_id)
        else:
            # Use default template for section's academic year
            template = TimetableTemplate.objects.filter(
                academic_year=section.academic_year,
                is_default=True,
                is_active=True
            ).first()

            if not template:
                return Response(
                    {'error': 'No default template found for this academic year'},
                    status=status.HTTP_404_NOT_FOUND
                )

        return Response(self._weekly_payload(template, section))

    @action(detail=False, methods=['get'])
    def my_section_weekly(self, request):
        """
        Weekly grid for a student's own current section (read-only).

        - student: their own section (no parameters).
        - parent: ?student=<id>, only for children linked to the parent.
        Anyone else gets 403; unknown, other-school or unlinked students are 404.
        """
        profile = getattr(request.user, 'profile', None)
        role = getattr(profile, 'role', None)
        org_id = getattr(profile, 'organization_id', None)
        if role not in ('student', 'parent') or org_id is None:
            return Response({'error': 'Only students and parents can use this view'},
                            status=status.HTTP_403_FORBIDDEN)

        students = Student.all_objects.filter(organization_id=org_id, deleted_at__isnull=True)
        if role == 'student':
            student = students.filter(user_profile=profile).select_related('current_section').first()
        else:
            student_id = request.query_params.get('student')
            if not student_id:
                return Response({'error': 'student parameter is required'},
                                status=status.HTTP_400_BAD_REQUEST)
            try:
                from academics.models_safety import parent_links_q
                student = students.filter(
                    pk=student_id, id__in=parent_links_q(profile).values('student_id'),
                ).select_related('current_section').first()
            except (DjangoValidationError, ValueError):
                student = None
        if student is None:
            raise Http404
        section = student.current_section
        if section is None:
            return Response({'error': 'No section assigned yet'}, status=status.HTTP_404_NOT_FOUND)

        template = TimetableTemplate.objects.filter(
            academic_year=section.academic_year, is_default=True, is_active=True,
            academic_year__organization_id=org_id,
        ).first()
        if template is None:
            return Response({'error': 'No default template found for this academic year'},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(self._weekly_payload(template, section))

    @action(detail=False, methods=['get'])
    def my_schedule(self, request):
        """
        Get the logged-in teacher's weekly schedule.
        Automatically uses the teacher's employee profile.
        """
        user = request.user

        try:
            # Get employee profile for logged-in user
            employee = EmployeeProfile.objects.get(user=user)
        except EmployeeProfile.DoesNotExist:
            return Response(
                {'error': 'No employee profile found for this user'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Use default template
        template = scope_by_organization(TimetableTemplate.objects.filter(
            is_default=True,
            is_active=True
        ), request, 'academic_year__organization').order_by('-academic_year__start_date').first()

        if not template:
            return Response(
                {'error': 'No default template found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Get all entries for this teacher
        entries = self.get_queryset().filter(
            template=template,
            teacher=employee,
            is_active=True
        ).order_by('day_of_week', 'period__display_order')

        # Group by day
        schedule = []
        for day in range(7):  # 0-6 (Monday-Sunday)
            day_entries = entries.filter(day_of_week=day)
            if day_entries.exists():
                schedule.append({
                    'day': day,
                    'day_name': dict(TimetableEntry.DAY_OF_WEEK_CHOICES)[day],
                    'entries': TimetableEntrySerializer(day_entries, many=True).data
                })

        result = {
            'teacher_id': str(employee.id),
            'teacher_name': employee.full_name,
            'schedule': schedule,
            'total_periods': entries.count()
        }

        serializer = TeacherScheduleSerializer(result)
        return Response(serializer.data)


class SubstitutionEntryViewSet(TimetableAccessMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing teacher substitutions.

    list: Get all substitution entries
    create: Create a new substitution (admin/staff only)
    retrieve: Get a specific substitution
    update: Update a substitution (admin only)
    partial_update: Partially update a substitution (admin only)
    destroy: Delete a substitution (admin only)
    approve: Approve a pending substitution
    """
    queryset = SubstitutionEntry.objects.select_related(
        'original_entry', 'substitute_teacher', 'created_by', 'approved_by'
    ).all()
    serializer_class = SubstitutionEntrySerializer
    permission_classes = [IsAuthenticated]
    filterset_fields = ['status', 'date', 'substitute_teacher', 'original_entry']
    search_fields = ['reason', 'notes', 'substitute_teacher__user__first_name']
    ordering_fields = ['date', 'created_at', 'status']
    ordering = ['-date', '-created_at']
    tenant_lookup = 'original_entry__template__academic_year__organization'
    # staff may request a substitution; approving / changing / removing is for admins
    write_actions = ('update', 'partial_update', 'destroy', 'approve', 'complete', 'cancel')

    def get_permissions(self):
        permissions = super().get_permissions()
        if self.action == 'create':
            permissions = [p for p in permissions if not isinstance(p, IsAuthenticated)]
            permissions.insert(0, IsStaffOrAdmin())
        return permissions

    def perform_create(self, serializer):
        """Set created_by to current user."""
        data = serializer.validated_data
        ensure_same_organization(self.request, data.get('original_entry'),
                                 attr='template.academic_year.organization_id')
        ensure_same_organization(self.request, data.get('substitute_teacher'),
                                 attr='user.organization_id')
        serializer.save(created_by=self.request.user.profile)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """
        Approve a pending substitution.
        Only staff/admin users can approve substitutions.
        """
        substitution = self.get_object()

        if substitution.status != 'pending':
            return Response(
                {'error': f'Cannot approve substitution with status: {substitution.status}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Approve the substitution
        substitution.approve(request.user.profile)

        serializer = self.get_serializer(substitution)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def complete(self, request, pk=None):
        """
        Mark a substitution as completed.
        """
        substitution = self.get_object()

        if substitution.status not in ['pending', 'approved']:
            return Response(
                {'error': f'Cannot complete substitution with status: {substitution.status}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        substitution.complete()

        serializer = self.get_serializer(substitution)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """
        Cancel a substitution.
        """
        substitution = self.get_object()

        if substitution.status == 'completed':
            return Response(
                {'error': 'Cannot cancel a completed substitution'},
                status=status.HTTP_400_BAD_REQUEST
            )

        substitution.cancel()

        serializer = self.get_serializer(substitution)
        return Response(serializer.data)
