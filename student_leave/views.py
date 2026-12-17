"""Student leave API (mounted at /student-leave/). See README.md for the rules."""
import uuid

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import mixins, serializers, status as http, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from academics.models import Student
from accounts.permissions import ADMIN_ROLES, get_role, is_group_viewer
from tenants.audit import record_audit
from tenants.mixins import require_organization

from . import services
from .models import StudentLeaveRequest
from .serializers import (
    StudentLeaveCreateSerializer, StudentLeaveRequestSerializer, can_cancel, clean_text,
)

PARENT, TEACHER = 'parent', 'school_staff'
ALLOWED_ROLES = (PARENT, TEACHER) + ADMIN_ROLES
MAX_NOTE = 300


class LeavePermission(BasePermission):
    """Parents, class teachers (school_staff) and admins only; a group viewer never writes."""
    message = 'You do not have access to student leave requests.'

    def has_permission(self, request, view):
        if get_role(request.user) not in ALLOWED_ROLES:
            return False
        if request.method not in SAFE_METHODS and is_group_viewer(request.user):
            self.message = 'Read-only access: group viewers cannot change leave requests.'
            return False
        return True


class LeavePagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100


def _uuid_or_none(value):
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _date_param(request, name):
    raw = request.query_params.get(name)
    if not raw:
        return None
    try:
        value = parse_date(raw)
    except ValueError:
        value = None
    if value is None:
        raise ValidationError({name: 'Use a date like 2026-12-31.'})
    return value


class StudentLeaveRequestViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                                 viewsets.GenericViewSet):
    permission_classes = [LeavePermission]
    serializer_class = StudentLeaveRequestSerializer
    pagination_class = LeavePagination
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    filter_backends = []
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']

    # ------------------------------------------------------------------ scoping
    @property
    def role(self):
        return get_role(self.request.user)

    def _children(self):
        from academics.views import parent_children_for_request
        return parent_children_for_request(self.request, self.request.user)

    def scoped_queryset(self):
        org = require_organization(self.request)
        qs = StudentLeaveRequest.all_objects.filter(organization=org, deleted_at__isnull=True,
                                                    student__deleted_at__isnull=True)
        if self.role == PARENT:
            qs = qs.filter(student_id__in=self._children().values('pk'))
        elif self.role == TEACHER:
            ids = services.teacher_section_ids(getattr(self.request.user, 'profile', None))
            qs = qs.filter(student__current_section_id__in=ids)
        return qs.select_related('student__current_section__grade', 'requested_by', 'decided_by')

    def get_queryset(self):
        qs = self.scoped_queryset()
        p = self.request.query_params
        if p.get('status'):
            wanted = [s.strip() for s in p['status'].split(',') if s.strip()]
            valid = {c for c, _ in StudentLeaveRequest.STATUS_CHOICES}
            if not wanted or any(s not in valid for s in wanted):
                raise ValidationError({'status': 'Use pending, approved, rejected or cancelled.'})
            qs = qs.filter(status__in=wanted)
        if p.get('student'):
            sid = _uuid_or_none(p['student'])
            if sid is None:
                raise ValidationError({'student': 'Not a valid id.'})
            qs = qs.filter(student_id=sid)
        if p.get('section'):
            sec = _uuid_or_none(p['section'])
            if sec is None:
                raise ValidationError({'section': 'Not a valid id.'})
            qs = qs.filter(student__current_section_id=sec)
        date_from, date_to = _date_param(self.request, 'date_from'), _date_param(self.request, 'date_to')
        if date_from:
            qs = qs.filter(to_date__gte=date_from)
        if date_to:
            qs = qs.filter(from_date__lte=date_to)
        return qs

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx['is_parent'] = self.role == PARENT
        return ctx

    def get_object(self):
        pk = _uuid_or_none(self.kwargs.get('pk'))
        if pk is None:
            raise NotFound()
        obj = self.scoped_queryset().filter(pk=pk).first()
        if obj is None:
            raise NotFound()
        return obj

    def _out(self, obj, code=http.HTTP_200_OK, **extra):
        data = dict(self.get_serializer(obj).data)
        data.update(extra)
        return Response(data, status=code)

    # ------------------------------------------------------------------ create
    def create(self, request, *args, **kwargs):
        org = require_organization(request)
        if self.role not in (PARENT,) + ADMIN_ROLES:
            raise PermissionDenied('Only a parent (or the school office) can apply for leave.')
        raw = request.data.get('student')
        if not raw:
            raise ValidationError({'student': 'Choose a child.'})
        sid = _uuid_or_none(raw)
        if self.role == PARENT:
            student = self._children().filter(pk=sid).first() if sid else None
        else:
            student = Student.objects.filter(pk=sid, organization=org, status='active').first() if sid else None
        if student is None:
            raise NotFound('Student not found.')
        ser = StudentLeaveCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        identical, clashing = services.find_overlap(student, d['from_date'], d['to_date'], d['half_day'], d['session'])
        if clashing:
            raise ValidationError({'from_date': 'This child already has a leave request for some of these dates.'})
        if identical is not None:
            obj = self.scoped_queryset().get(pk=identical.pk)
            return self._out(obj, merged=True)

        guardian = services.guardian_of(request, request.user) if self.role == PARENT else None
        with transaction.atomic():
            obj = StudentLeaveRequest.all_objects.create(
                organization=org, student=student, requested_by=request.user, guardian=guardian,
                from_date=d['from_date'], to_date=d['to_date'], reason_type=d['reason_type'],
                reason=d['reason'], half_day=d['half_day'], session=d['session'],
                attachment=d.get('attachment') or None)
            record_audit(request, org, 'student_leave_create', obj, extra=_audit_extra(obj))
        obj = self.scoped_queryset().get(pk=obj.pk)
        services.notify_teachers_of_request(obj)
        return self._out(obj, http.HTTP_201_CREATED)

    # ------------------------------------------------------------------ cancel (parent)
    def partial_update(self, request, *args, **kwargs):
        if self.role != PARENT:
            raise PermissionDenied('Only the parent can cancel a leave request.')
        obj = self.get_object()
        body = request.data
        if set(body.keys()) != {'status'} or body.get('status') != StudentLeaveRequest.CANCELLED:
            raise ValidationError({'status': 'The only change allowed is {"status": "cancelled"}.'})
        with transaction.atomic():
            fresh = StudentLeaveRequest.all_objects.select_for_update().get(pk=obj.pk)
            if not can_cancel(fresh, timezone.localdate()):
                raise ValidationError({'status': 'This leave can no longer be cancelled.'})
            fresh.status = StudentLeaveRequest.CANCELLED
            fresh.save(update_fields=['status', 'updated_at'])
            record_audit(request, fresh.organization, 'student_leave_cancel', fresh, extra=_audit_extra(fresh))
        return self._out(self.get_object())

    # ------------------------------------------------------------------ delete (admin, soft)
    def destroy(self, request, *args, **kwargs):
        if self.role not in ADMIN_ROLES:
            raise PermissionDenied('Only the school office can delete a leave request.')
        obj = self.get_object()
        raw = StudentLeaveRequest.all_objects.get(pk=obj.pk)
        raw.soft_delete(request.user)
        record_audit(request, raw.organization, 'student_leave_delete', raw, extra=_audit_extra(raw))
        return Response(status=http.HTTP_204_NO_CONTENT)

    # ------------------------------------------------------------------ decisions
    def _decide(self, request, new_status, action_name):
        if self.role not in (TEACHER,) + ADMIN_ROLES:
            raise PermissionDenied('Only the class teacher or the school office can decide a leave request.')
        obj = self.get_object()
        note = clean_text(request.data.get('note', request.data.get('decision_note', '')), MAX_NOTE, 'note')
        with transaction.atomic():
            fresh = StudentLeaveRequest.all_objects.select_for_update().get(pk=obj.pk)
            if fresh.status != StudentLeaveRequest.PENDING:
                raise ValidationError({'status': f'This request is already {fresh.status}.'})
            fresh.status = new_status
            fresh.decided_by, fresh.decided_at, fresh.decision_note = request.user, timezone.now(), note
            fresh.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_note', 'updated_at'])
            record_audit(request, fresh.organization, action_name, fresh, extra=_audit_extra(fresh))
        obj = self.get_object()
        services.notify_parents_of_decision(obj)
        return self._out(obj)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        return self._decide(request, StudentLeaveRequest.APPROVED, 'student_leave_approve')

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        return self._decide(request, StudentLeaveRequest.REJECTED, 'student_leave_reject')

    @action(detail=False, methods=['get'], url_path='pending-count')
    def pending_count(self, request):
        if self.role == PARENT:
            raise PermissionDenied('Only staff can see the pending count.')
        return Response({'count': self.scoped_queryset().filter(status=StudentLeaveRequest.PENDING).count()})


def _audit_extra(obj):
    """Ids, dates and codes only: never the reason, the decision note, names or the file."""
    return {
        'student_id': str(obj.student_id), 'from_date': obj.from_date.isoformat(),
        'to_date': obj.to_date.isoformat(), 'status': obj.status, 'reason_type': obj.reason_type,
        'half_day': obj.half_day,
    }


class ParentChildrenSummaryView(APIView):
    """Upcoming (pending or approved) leave per child, for the parent's home and child pages."""
    permission_classes = [LeavePermission]

    def get(self, request):
        if get_role(request.user) != PARENT:
            raise PermissionDenied('Only parents can use this.')
        require_organization(request)
        from academics.views import parent_children_for_request
        children = list(parent_children_for_request(request, request.user).order_by('first_name', 'last_name'))
        today = timezone.localdate()
        by_child = {c.pk: [] for c in children}
        rows = StudentLeaveRequest.all_objects.filter(
            student_id__in=list(by_child), deleted_at__isnull=True, to_date__gte=today,
            status__in=StudentLeaveRequest.ACTIVE_STATUSES,
        ).order_by('from_date', 'created_at')
        for r in rows:
            by_child[r.student_id].append({
                'id': str(r.id), 'from_date': r.from_date.isoformat(), 'to_date': r.to_date.isoformat(),
                'status': r.status, 'half_day': r.half_day, 'session': r.session, 'reason_type': r.reason_type,
            })
        return Response({'results': [{
            'student_id': str(c.pk), 'student_name': c.full_name,
            'upcoming': by_child[c.pk][:5], 'pending_count': sum(1 for u in by_child[c.pk] if u['status'] == 'pending'),
        } for c in children]})
