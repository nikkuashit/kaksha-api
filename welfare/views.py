import csv
from collections import defaultdict
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.http import HttpResponse
from rest_framework import filters, serializers as drf_serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.permissions import (
    CLERK_ROLES, SAFE_METHODS, STAFF_ROLES, CLERK, IsSchoolAdmin, IsStaffOrAdmin, SCHOOL_STAFF, _RolePermission,
    get_role,
)
from academics.models import Student
from kaksha.csv_safe import safe_row
from tenants.permissions import IsSameTenant
from tenants.mixins import TenantScopedViewSetMixin, require_organization, scope_by_organization

from . import services
from .models import FeeScholarshipLine, Scholarship, StudentCategory, StudentScholarship
from .serializers import (
    ScholarshipSerializer, StudentCategorySerializer, StudentScholarshipSerializer,
)


class StudentCategoryAccess(_RolePermission):
    """Read: teachers (own sections only, see the view), admin, clerk. Write (RTE / quota tags feed
    fee and statutory decisions): school admin or clerk only."""
    message = 'Only the school office can change admission categories.'
    roles = STAFF_ROLES + (CLERK,)

    def has_permission(self, request, view):
        role = get_role(request.user)
        if request.method in SAFE_METHODS:
            return role in self.roles
        return role in CLERK_ROLES


class StudentCategoryViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """Admission category tag per student. POST is an upsert on the student."""
    queryset = StudentCategory.objects.select_related('student')
    serializer_class = StudentCategorySerializer
    permission_classes = [StudentCategoryAccess]
    http_method_names = ['get', 'post', 'put', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        qs = super().get_queryset()
        if get_role(self.request.user) == SCHOOL_STAFF:
            from conduct.access import teacher_section_ids
            qs = qs.filter(student__current_section_id__in=teacher_section_ids(self.request.user))
        p = self.request.query_params
        if p.get('student'):
            qs = qs.filter(student_id=p['student'])
        if p.get('category'):
            qs = qs.filter(category=p['category'])
        if p.get('is_rte') is not None:
            qs = qs.filter(is_rte=p['is_rte'].lower() == 'true')
        return qs

    def create(self, request, *args, **kwargs):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        org = require_organization(request)
        student = ser.validated_data['student']
        data = {k: v for k, v in ser.validated_data.items() if k != 'student'}
        obj = StudentCategory.all_objects.filter(student=student).first()
        if obj is None:
            obj = StudentCategory(student=student, organization=org)
        for k, v in data.items():
            setattr(obj, k, v)
        created = obj._state.adding
        obj.save()
        return Response(self.get_serializer(obj).data,
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


    def perform_update(self, serializer):
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError:
            raise drf_serializers.ValidationError({'student': 'This student already has an admission category.'})


class ScholarshipViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    queryset = Scholarship.objects.prefetch_related('applicable_fee_heads')
    serializer_class = ScholarshipSerializer
    permission_classes = [IsSchoolAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'sponsor']
    ordering = ['name']

    def get_queryset(self):
        qs = super().get_queryset()
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == 'true')
        return qs

    def destroy(self, request, *args, **kwargs):
        sch = self.get_object()
        sch.is_active = False
        sch.save(update_fields=['is_active', 'updated_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)


class StudentScholarshipViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """Awards. Creating an active award reduces the student's unpaid invoices."""
    queryset = StudentScholarship.objects.select_related(
        'student', 'student__current_section__grade', 'scholarship').prefetch_related('lines')
    serializer_class = StudentScholarshipSerializer
    permission_classes = [IsSchoolAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['student__first_name', 'student__last_name', 'student__admission_number',
                     'scholarship__name']

    def get_queryset(self):
        qs = super().get_queryset()
        p = self.request.query_params
        for key, lookup in (('student', 'student_id'), ('scholarship', 'scholarship_id'), ('status', 'status')):
            if p.get(key):
                qs = qs.filter(**{lookup: p[key]})
        return qs

    def _apply(self, award):
        if award.status == 'active':
            return services.apply_award_to_open_fees(award)
        return services.remove_award_lines(award)

    def create(self, request, *args, **kwargs):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                award = ser.save(organization=require_organization(request),
                                 awarded_by=getattr(request.user, 'profile', None))
                summary = self._apply(award)
        except IntegrityError:
            raise drf_serializers.ValidationError('This student already holds this scholarship.')
        return Response({**self.get_serializer(award).data, 'invoice_summary': summary},
                        status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        award = self.get_object()
        old_status, old_value = award.status, award.effective_value
        old_student_id, old_scholarship_id = award.student_id, award.scholarship_id
        ser = self.get_serializer(award, data=request.data, partial=partial)
        ser.is_valid(raise_exception=True)
        new_student = ser.validated_data.get('student')
        if new_student is not None and new_student.pk != old_student_id:
            # The award's discount lines belong to the old student's invoices. Unpaid ones are
            # cleaned below; paid invoices keep their discount, so those awards cannot move.
            if any(not services._locked(l.student_fee) for l in award.lines.select_related('student_fee')):
                raise drf_serializers.ValidationError(
                    {'student': 'This award already discounted paid invoices; revoke it and award it again.'})
        try:
            with transaction.atomic():
                if new_student is not None and new_student.pk != old_student_id:
                    services.remove_award_lines(award)  # old student's unpaid invoices
                award = ser.save()
                summary = None
                if (award.status != old_status or award.effective_value != old_value
                        or award.student_id != old_student_id or award.scholarship_id != old_scholarship_id):
                    summary = self._apply(award)
        except IntegrityError:
            raise drf_serializers.ValidationError('This student already holds this scholarship.')
        return Response({**self.get_serializer(award).data, 'invoice_summary': summary})

    def destroy(self, request, *args, **kwargs):
        """Soft: the award is revoked and taken off unpaid invoices; paid invoices keep it."""
        award = self.get_object()
        award.status = 'revoked'
        award.save(update_fields=['status', 'updated_at'])
        services.remove_award_lines(award)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def revoke(self, request, pk=None):
        award = self.get_object()
        award.status = 'revoked'
        remarks = request.data.get('remarks') if hasattr(request.data, 'get') else None
        if isinstance(remarks, str):
            award.remarks = remarks
        award.save(update_fields=['status', 'remarks', 'updated_at'])
        summary = services.remove_award_lines(award)
        return Response({**self.get_serializer(award).data, 'invoice_summary': summary})

    @action(detail=True, methods=['post'], url_path='apply')
    def apply_now(self, request, pk=None):
        """Re-run the award on the student's unpaid invoices (e.g. after new invoices were created)."""
        award = self.get_object()
        if award.status != 'active':
            return Response({'error': 'Only an active award can be applied.'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(services.apply_award_to_open_fees(award))


class WelfareReportViewSet(viewsets.ViewSet):
    """Scholarship / RTE report: counts and amounts per class."""
    permission_classes = [IsSchoolAdmin, IsSameTenant]

    @action(detail=False, methods=['get'])
    def summary(self, request):
        p = request.query_params
        students = scope_by_organization(Student.objects.all(), request).select_related(
            'current_section__grade')
        if p.get('academic_year'):
            students = students.filter(academic_year_id=p['academic_year'])
        grade_of = {}
        for s in students:
            sec = s.current_section
            grade_of[s.pk] = (sec.grade.name if sec and sec.grade_id else 'Unassigned',
                              sec.grade.number if sec and sec.grade_id else 999)

        rows = defaultdict(lambda: {'students': 0, 'rte_students': 0, 'quota_students': 0,
                                    'scholarship_students': 0, 'scholarship_awards': 0,
                                    'scholarship_amount': Decimal('0.00')})
        order = {}
        for sid, (name, num) in grade_of.items():
            rows[name]['students'] += 1
            order[name] = num

        cats = scope_by_organization(StudentCategory.objects.all(), request)
        for c in cats:
            if c.student_id not in grade_of:
                continue
            name = grade_of[c.student_id][0]
            if c.is_rte:
                rows[name]['rte_students'] += 1
            if c.category not in ('general',):
                rows[name]['quota_students'] += 1
        category_counts = defaultdict(int)
        for c in cats:
            if c.student_id in grade_of:
                category_counts[c.category] += 1

        awards = scope_by_organization(StudentScholarship.objects.filter(status='active'), request)
        seen = set()
        for a in awards:
            if a.student_id not in grade_of:
                continue
            name = grade_of[a.student_id][0]
            rows[name]['scholarship_awards'] += 1
            if a.student_id not in seen:
                seen.add(a.student_id)
                rows[name]['scholarship_students'] += 1
        lines = FeeScholarshipLine.objects.filter(
            award__organization=getattr(request, 'organization', None)) \
            if getattr(request, 'organization', None) is not None else FeeScholarshipLine.objects.all()
        for line in lines.select_related('award'):
            sid = line.award.student_id
            if sid in grade_of:
                rows[grade_of[sid][0]]['scholarship_amount'] += line.amount

        results = [{'grade': name, **vals} for name, vals in sorted(rows.items(), key=lambda kv: (order.get(kv[0], 999), kv[0]))]
        totals = {k: sum((r[k] for r in results), 0 if k != 'scholarship_amount' else Decimal('0.00'))
                  for k in ('students', 'rte_students', 'quota_students', 'scholarship_students',
                            'scholarship_awards', 'scholarship_amount')}
        if p.get('export') == 'csv':
            resp = HttpResponse(content_type='text/csv')
            resp['Content-Disposition'] = 'attachment; filename="scholarship_rte_report.csv"'
            w = csv.writer(resp)
            w.writerow(['Class', 'Students', 'RTE students', 'Quota/category students',
                        'Scholarship students', 'Awards', 'Scholarship amount'])
            for r in results:
                w.writerow(safe_row([r['grade'], r['students'], r['rte_students'], r['quota_students'],
                                     r['scholarship_students'], r['scholarship_awards'], r['scholarship_amount']]))
            w.writerow(['Total', totals['students'], totals['rte_students'], totals['quota_students'],
                        totals['scholarship_students'], totals['scholarship_awards'], totals['scholarship_amount']])
            return resp
        return Response({'results': results, 'totals': totals, 'category_counts': dict(category_counts)})
