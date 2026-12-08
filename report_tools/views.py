"""Absentee report, custom lists, report queue and system banners (see report_tools/__init__)."""
import logging

from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import (
    IsSchoolAdmin, IsStaffOrAdmin, get_role, is_school_admin, is_super_admin,
)
from academics.models import Student
from tenants.audit import record_audit
from tenants.mixins import FeatureGatedViewSetMixin, TenantScopedViewSetMixin, require_organization
from tenants.permissions import IsSameTenant

from . import absence, jobs, listdef, renderers
from .models import ReportJob, SavedList, SystemBanner
from .serializers import (
    AbsenceSettingsSerializer, ReportJobSerializer, SavedListSerializer, SystemBannerSerializer,
)

logger = logging.getLogger(__name__)


def _audit(request, org, action_name, obj, extra=None):
    try:
        record_audit(request, org, action_name, obj, extra=extra)
    except Exception:  # noqa: BLE001
        logger.exception('audit failed')


def _wm(request, org):
    return renderers.clean_watermark(
        request.data.get('watermark'), school_name=org.name,
        user_name=request.user.get_full_name() or request.user.username)


def _file_format(request):
    fmt = request.data.get('format', 'pdf')
    if fmt not in renderers.FORMATS:
        raise ValidationError({'format': 'format must be pdf, excel or csv'})
    return fmt


def _create_job(request, org, kind, params, fmt, title=''):
    job = ReportJob.all_objects.create(
        organization=org, requested_by=request.user, kind=kind, params=params, file_format=fmt,
        watermark=_wm(request, org) if fmt == 'pdf' else {}, title=title)
    jobs.stamp_acting(job, request.user)
    job.save(update_fields=['acting_group', 'acting_group_role'])
    job = jobs.submit(job)
    _audit(request, org, 'export', job, extra={'kind': kind, 'format': fmt, 'status': job.status})
    return Response(ReportJobSerializer(job, context={'request': request}).data, status=status.HTTP_201_CREATED)


# ------------------------------------------------------------------ absentee report

class ExportThrottleMixin:
    """Export actions share the `report_export` throttle scope; other actions are unscoped."""

    def get_throttles(self):
        self.throttle_scope = 'report_export' if getattr(self, 'action', None) == 'export' else None
        return super().get_throttles()


class AbsenteeReportViewSet(ExportThrottleMixin, FeatureGatedViewSetMixin, viewsets.ViewSet):
    required_feature = 'reports'
    permission_classes = [IsStaffOrAdmin]

    def get_permissions(self):
        if self.action == 'update_settings' and self.request.method == 'PUT':
            self.permission_classes = [IsSchoolAdmin]
        return super().get_permissions() + [IsSameTenant()]

    def _params(self, org, source):
        try:
            return absence.resolve_params(org, source)
        except absence.ReportParamError as exc:
            raise ValidationError({'detail': str(exc)})

    def list(self, request):
        """GET ?date_from&date_to&section&grade&threshold_percent&threshold_days&min_days&chronic_only"""
        org = require_organization(request)
        return Response(absence.compute(org, self._params(org, request.query_params)))

    @action(detail=False, methods=['get', 'put'], url_path='settings')
    def update_settings(self, request):
        org = require_organization(request)
        row = absence.get_settings(org, create=request.method == 'PUT')
        if request.method == 'PUT':
            ser = AbsenceSettingsSerializer(row, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            ser.save()
            _audit(request, org, 'update', row)
        return Response(AbsenceSettingsSerializer(row).data)

    @action(detail=False, methods=['post'])
    def export(self, request):
        """POST {format, watermark?: {enabled, text}, filters: {same params as the report}}"""
        org = require_organization(request)
        fmt = _file_format(request)
        filters = request.data.get('filters') or {}
        if not isinstance(filters, dict):
            raise ValidationError({'filters': 'filters must be an object'})
        p = self._params(org, filters)
        stored = {k: (v.isoformat() if hasattr(v, 'isoformat') else (str(v) if v is not None else None))
                  for k, v in p.items() if k != 'chronic_only'}
        stored['chronic_only'] = p['chronic_only']
        return _create_job(request, org, ReportJob.KIND_ABSENTEE, stored, fmt, title='Absentee report')

    @action(detail=False, methods=['get'], url_path=r'student/(?P<student_id>[^/.]+)')
    def student(self, request, student_id=None):
        """Chronic-absence flag for one student (last `lookback_days`)."""
        org = require_organization(request)
        try:
            st = Student.objects.filter(organization=org, pk=student_id).first()
        except Exception:  # noqa: BLE001 - malformed id
            st = None
        if st is None:
            raise Http404
        return Response(absence.student_flag(org, st))


# ------------------------------------------------------------------ custom lists

class CustomListViewSet(ExportThrottleMixin, TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'reports'
    permission_classes = [IsStaffOrAdmin]
    serializer_class = SavedListSerializer
    queryset = SavedList.all_objects.all()
    http_method_names = ['get', 'post', 'put', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        qs = super().get_queryset()
        if qs is None:
            return qs
        role = get_role(self.request.user)
        allowed = [k for k, v in listdef.ENTITIES.items() if role in v['roles']]
        return qs.filter(entity__in=allowed).filter(
            Q(owner=self.request.user) | Q(is_shared=True)).select_related('owner')

    def _check(self, serializer):
        data = serializer.validated_data
        inst = serializer.instance
        try:
            clean = listdef.validate_definition(
                self.request.user, data.get('entity', getattr(inst, 'entity', None)),
                data.get('columns', getattr(inst, 'columns', None)),
                data.get('filters', getattr(inst, 'filters', {})))
        except listdef.DefinitionError as exc:
            raise ValidationError({'detail': str(exc)})
        return clean

    def _may_edit(self, obj):
        return obj.owner_id == self.request.user.id or is_school_admin(self.request.user)

    def perform_create(self, serializer):
        org = require_organization(self.request)
        clean = self._check(serializer)
        obj = serializer.save(organization=org, owner=self.request.user, **clean)
        _audit(self.request, org, 'create', obj)

    def perform_update(self, serializer):
        if not self._may_edit(serializer.instance):
            raise PermissionDenied('Only the owner or a school admin can change this list.')
        clean = self._check(serializer)
        obj = serializer.save(**clean)
        _audit(self.request, obj.organization, 'update', obj)

    def perform_destroy(self, instance):
        if not self._may_edit(instance):
            raise PermissionDenied('Only the owner or a school admin can delete this list.')
        _audit(self.request, instance.organization, 'delete', instance)
        instance.delete()

    @action(detail=False, methods=['get'])
    def catalog(self, request):
        return Response({'entities': listdef.catalog(request.user)})

    def _run_definition(self, request, d):
        org = require_organization(request)
        try:
            clean = listdef.validate_definition(request.user, d.get('entity'), d.get('columns'), d.get('filters'))
        except listdef.DefinitionError as exc:
            raise ValidationError({'detail': str(exc)})
        return org, clean

    @action(detail=False, methods=['post'])
    def preview(self, request):
        """POST {entity, columns, filters}: first rows of an unsaved definition."""
        org, clean = self._run_definition(request, request.data)
        headers, rows, total = listdef.run(org, clean, limit=listdef.PREVIEW_LIMIT)
        return Response({'columns': headers, 'rows': rows, 'total': total, 'truncated': total > len(rows)})

    @action(detail=True, methods=['get', 'post'])
    def run(self, request, pk=None):
        obj = self.get_object()
        org, clean = self._run_definition(request, {'entity': obj.entity, 'columns': obj.columns, 'filters': obj.filters})
        headers, rows, total = listdef.run(org, clean, limit=listdef.PREVIEW_LIMIT)
        return Response({'columns': headers, 'rows': rows, 'total': total, 'truncated': total > len(rows)})

    @action(detail=False, methods=['post'], url_path='export')
    def export(self, request):
        """POST {format, watermark?, list_id | {entity, columns, filters}, title?}"""
        org = require_organization(request)
        fmt = _file_format(request)
        title = str(request.data.get('title') or '')[:120]
        definition = request.data
        if request.data.get('list_id'):
            try:
                obj = self.get_queryset().get(pk=request.data['list_id'])
            except Exception:  # noqa: BLE001 - missing, not visible, or malformed id
                raise Http404
            definition = {'entity': obj.entity, 'columns': obj.columns, 'filters': obj.filters}
            title = title or obj.name
        _, clean = self._run_definition(request, definition)
        return _create_job(request, org, ReportJob.KIND_CUSTOM_LIST, clean, fmt, title=title)


# ------------------------------------------------------------------ report queue

class ReportJobViewSet(FeatureGatedViewSetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                       mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """My report jobs. GET list/detail, POST retry, DELETE (also removes the file)."""
    required_feature = 'reports'
    permission_classes = [IsStaffOrAdmin]
    serializer_class = ReportJobSerializer
    pagination_class = None

    def get_permissions(self):
        return super().get_permissions() + [IsSameTenant()]

    def get_queryset(self):
        org = getattr(self.request, 'organization', None)
        if org is None:
            return ReportJob.all_objects.none()
        return ReportJob.all_objects.filter(organization=org, requested_by=self.request.user)

    def list(self, request, *args, **kwargs):
        qs = self.get_queryset()[:50]
        return Response(self.get_serializer(qs, many=True).data)

    def perform_destroy(self, instance):
        jobs.delete_file(instance)
        instance.delete()

    @action(detail=True, methods=['post'])
    def retry(self, request, pk=None):
        job = self.get_object()
        if job.status not in (ReportJob.FAILED, ReportJob.DONE) and not job.is_expired:
            raise ValidationError({'detail': 'Only failed or expired jobs can be retried.'})
        if job.status == ReportJob.DONE and not job.is_expired:
            raise ValidationError({'detail': 'This export is still available.'})
        jobs.delete_file(job)
        job.status, job.attempts, job.error = ReportJob.QUEUED, 0, ''
        job.expires_at = None
        jobs.stamp_acting(job, request.user)
        job.save()
        job = jobs.submit(job)
        return Response(self.get_serializer(job).data)


# ------------------------------------------------------------------ banners

def _active_q(now):
    return (Q(starts_at__isnull=True) | Q(starts_at__lte=now)) & (Q(ends_at__isnull=True) | Q(ends_at__gt=now))


class ActiveBannersView(APIView):
    """GET: banners to show this user right now (platform-wide + their school's, audience-filtered)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        role = get_role(request.user)
        org = getattr(request, 'organization', None)
        scope = Q(organization__isnull=True)
        if org is not None:
            scope |= Q(organization=org)
        qs = SystemBanner.objects.filter(is_active=True).filter(scope).filter(_active_q(timezone.now()))
        out = []
        for b in qs:
            if b.audience_roles and role not in b.audience_roles:
                continue
            out.append({'id': str(b.id), 'message': b.message, 'level': b.level,
                        'ends_at': b.ends_at, 'dismissible': b.level != SystemBanner.CRITICAL})
        order = {'critical': 0, 'warning': 1, 'info': 2}
        out.sort(key=lambda x: order[x['level']])
        return Response({'results': out})


class IsBannerManager(IsAuthenticated):
    """School admins (incl. a group_admin acting in a member school) of the school in context; super_admin anywhere."""

    def has_permission(self, request, view):
        if not (super().has_permission(request, view) and is_school_admin(request.user)):
            return False
        if is_super_admin(request.user):
            return True  # may manage platform-wide banners with no school selected
        return IsSameTenant().has_permission(request, view)


class BannerViewSet(viewsets.ModelViewSet):
    """
    Manage banners. school_admin: their own school's only. super_admin: platform-wide banners
    (send `"scope": "platform"`) and, with a school selected (X-Org-Slug), that school's.
    """
    permission_classes = [IsBannerManager]
    serializer_class = SystemBannerSerializer
    http_method_names = ['get', 'post', 'put', 'patch', 'delete', 'head', 'options']
    pagination_class = None

    def _own_org(self):
        # request.organization is the school in context (validated by TenantMiddleware), which is also the
        # school a group_admin is acting in; their own profile has no school.
        return getattr(self.request, 'organization', None)

    def get_queryset(self):
        org = self._own_org()
        if is_super_admin(self.request.user):
            scope = Q(organization__isnull=True) | (Q(organization=org) if org else Q(pk__in=[]))
        else:
            scope = Q(organization=org) if org else Q(pk__in=[])
        return SystemBanner.objects.filter(scope)

    def perform_create(self, serializer):
        org = self._own_org()
        if is_super_admin(self.request.user) and self.request.data.get('scope') == 'platform':
            org = None
        elif org is None:
            raise ValidationError({'detail': 'Select a school first (or use scope=platform).'})
        obj = serializer.save(organization=org, created_by=self.request.user)
        _audit(self.request, org, 'create', obj)

    def perform_update(self, serializer):
        obj = serializer.save()
        _audit(self.request, obj.organization, 'update', obj)

    def perform_destroy(self, instance):
        _audit(self.request, instance.organization, 'delete', instance)
        instance.delete()


class ChronicSummaryView(FeatureGatedViewSetMixin, APIView):
    """GET: chronic-absence summary for the Today banner (staff/admin). Part of the 'reports' plan feature."""
    required_feature = 'reports'
    permission_classes = [IsStaffOrAdmin, IsSameTenant]

    def get(self, request):
        return Response(absence.chronic_summary(require_organization(request)))
