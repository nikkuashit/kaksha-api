"""Behaviour & counselling log endpoints (mounted at /conduct/).

    entries/                  GET list (filters), POST create     admin, counsellor, teacher
    entries/<id>/             GET, PATCH/PUT, DELETE (soft)       same; teachers only their own
    my-children/<student>/    GET shared entries (read-only)      parent of that child
"""
import datetime

from django.db.models import Q
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import COUNSELLOR_ROLES, SCHOOL_STAFF, get_role
from academics.models import Student
from academics.soft_delete import soft_delete_instance
from tenants.audit import record_audit
from tenants.mixins import TenantScopedViewSetMixin, require_organization
from tenants.permissions import IsSameTenant

from .access import is_counsellor_or_admin, level_for, teacher_section_ids
from .models import BehaviourEntry
from .serializers import BehaviourEntrySerializer, ParentBehaviourSerializer

AUDIT_FIELDS = ('entry_type', 'severity', 'occurred_on', 'follow_up_date', 'follow_up_done',
                'visible_to_parents')


class IsConductStaff(BasePermission):
    """Admin, counsellor, teacher. Not clerk, accountant, nurse, parent, student, driver."""
    message = 'You do not have access to the behaviour log.'

    def has_permission(self, request, view):
        return get_role(request.user) in COUNSELLOR_ROLES + (SCHOOL_STAFF,)


def _audit(request, action, entry, fields=None, extra=None):
    payload = {'student_id': str(entry.student_id), 'entry_type': entry.entry_type}
    if fields is not None:
        payload['fields'] = sorted(fields)  # names only, never the text
    if extra:
        payload.update(extra)
    record_audit(request, entry.organization, action, entry, extra=payload)


class BehaviourEntryViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    serializer_class = BehaviourEntrySerializer
    permission_classes = [IsAuthenticated, IsConductStaff]
    queryset = BehaviourEntry.objects.select_related('student', 'author')
    http_method_names = ['get', 'post', 'put', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        qs = super().get_queryset().filter(student__deleted_at__isnull=True)
        user = self.request.user
        if not is_counsellor_or_admin(user):
            qs = qs.exclude(entry_type='counsellor').filter(
                student__current_section_id__in=teacher_section_ids(user))
        p = self.request.query_params
        if p.get('student'):
            qs = qs.filter(student_id=p['student'])
        if p.get('entry_type'):
            qs = qs.filter(entry_type=p['entry_type'])
        if p.get('severity'):
            qs = qs.filter(severity=p['severity'])
        if p.get('date_from'):
            qs = qs.filter(occurred_on__gte=p['date_from'])
        if p.get('date_to'):
            qs = qs.filter(occurred_on__lte=p['date_to'])
        if p.get('follow_up') == 'pending':
            qs = qs.filter(follow_up_done=False).exclude(follow_up='', follow_up_date__isnull=True)
        if p.get('search'):
            s = p['search']
            qs = qs.filter(Q(title__icontains=s) | Q(student__first_name__icontains=s)
                           | Q(student__last_name__icontains=s))
        return qs

    def _check_student_access(self, student):
        if level_for(self.request, student) not in ('full', 'teacher'):
            raise PermissionDenied('You cannot add entries for this student.')

    def _check_owner(self, entry):
        if not is_counsellor_or_admin(self.request.user) and entry.author_id != self.request.user.id:
            raise PermissionDenied('You can only change entries you wrote.')

    def perform_create(self, serializer):
        self._check_student_access(serializer.validated_data['student'])
        entry = serializer.save(organization=require_organization(self.request),
                                author=self.request.user)
        _audit(self.request, 'create', entry, AUDIT_FIELDS)

    def perform_update(self, serializer):
        self._check_owner(serializer.instance)
        entry = serializer.save()
        _audit(self.request, 'update', entry, serializer.validated_data.keys())

    def perform_destroy(self, instance):
        self._check_owner(instance)
        soft_delete_instance(self.request, instance, 'behaviour_entry')

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        # Same read-audit as retrieve, once per request: how many of the returned entries are
        # sensitive (counsellor sessions or entries holding private notes). Counts only, no ids/text.
        rows = response.data.get('results', []) if isinstance(response.data, dict) else response.data
        ids = [r.get('id') for r in rows if isinstance(r, dict) and r.get('id')]
        if ids:
            sensitive = BehaviourEntry.objects.filter(pk__in=ids).filter(
                Q(entry_type='counsellor') | ~Q(private_notes='')).count()
            if sensitive:
                record_audit(request, require_organization(request), 'view_behaviour',
                             ('conduct.BehaviourEntry', '', 'behaviour entries list'),
                             extra={'scope': 'list', 'sensitive_entries': sensitive, 'returned_entries': len(ids)})
        return response

    def retrieve(self, request, *args, **kwargs):
        entry = self.get_object()
        if entry.entry_type == 'counsellor' or entry.private_notes:
            _audit(request, 'view_behaviour', entry)
        return Response(self.get_serializer(entry).data)


class ParentBehaviourView(APIView):
    """GET /conduct/my-children/<student_id>/ : shared entries for the parent's child.
    Unlinked or other families' children are a 404 (never confirms existence)."""
    permission_classes = [IsAuthenticated, IsSameTenant]

    def get(self, request, student_id):
        org = require_organization(request)
        student = (Student.objects.select_related('current_section')
                   .filter(organization=org, id=student_id).first())
        if (student is None or get_role(request.user) != 'parent'
                or level_for(request, student) != 'parent'):
            raise NotFound('Student not found.')
        rows = BehaviourEntry.objects.filter(
            organization=org, student=student, visible_to_parents=True)
        return Response(ParentBehaviourSerializer(rows, many=True).data)


class FollowUpSummaryView(APIView):
    """GET /conduct/summary/ : counts for the list header (admin, counsellor, teacher scope)."""
    permission_classes = [IsAuthenticated, IsSameTenant, IsConductStaff]

    def get(self, request):
        org = require_organization(request)
        qs = BehaviourEntry.objects.filter(organization=org, student__deleted_at__isnull=True)
        if not is_counsellor_or_admin(request.user):
            qs = qs.exclude(entry_type='counsellor').filter(
                student__current_section_id__in=teacher_section_ids(request.user))
        today = timezone.localdate()
        return Response({
            'total': qs.count(),
            'last_30_days': qs.filter(occurred_on__gte=today - datetime.timedelta(days=30)).count(),
            'follow_ups_pending': qs.filter(follow_up_done=False, follow_up_date__isnull=False).count(),
            'follow_ups_overdue': qs.filter(follow_up_done=False, follow_up_date__lt=today).count(),
        })
