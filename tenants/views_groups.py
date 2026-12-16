"""School-group (chain) endpoints. See tenants/GROUPS.md.

    /groups/mine/                       group_admin (super_admin: every group)
    /groups/<id>/dashboard|billing/     owner, viewer, super_admin
    /groups/<id>/reports/<kind>/        owner (+ viewer for fees/attendance), super_admin
    /groups/<id>/schools/  (POST)       owner, super_admin
    /tenants/groups/...                 super_admin only (CRUD, attach/detach, members)
"""
import logging
from datetime import date

from django.contrib.auth.models import User
from django.db import transaction
from django.http import Http404, HttpResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import UserProfile
from accounts.permissions import GROUP_ADMIN, IsSuperAdmin, get_raw_role
from accounts.utils import generate_username
from report_tools import renderers

from . import group_services as svc
from .audit import record_audit
from .models import GroupMembership, Organization, SchoolGroup
from .provisioning import create_school_with_admin, generate_password
from .serializers_groups import (
    AttachSerializer, MemberAddSerializer, MemberSerializer, SchoolCreateSerializer, SchoolGroupSerializer,
)

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ access helpers

class IsGroupAdminOrSuperAdmin(IsAuthenticated):
    message = 'Only school group administrators can do this.'

    def has_permission(self, request, view):
        return (super().has_permission(request, view)
                and get_raw_role(request.user) in (GROUP_ADMIN, 'super_admin'))


def resolve_group(request, group_id, owner_only=False):
    """-> (group, role) where role is 'owner' | 'viewer' | 'super_admin'.

    A group the caller has no ACTIVE membership in (or an inactive group) is a 404, so
    group ids of other chains are never confirmed. A viewer on an owner-only action is 403."""
    raw = get_raw_role(request.user)
    if raw == 'super_admin':
        group = SchoolGroup.objects.filter(pk=group_id).first()
        role = 'super_admin'
    else:
        membership = svc.memberships_for(request.user).filter(group_id=group_id).first()
        group = membership.group if membership else None
        role = membership.role if membership else None
    if group is None:
        raise Http404
    if owner_only and role == GroupMembership.VIEWER:
        raise PermissionDenied('Only group owners can do this.')
    return group, role


def _audit(request, org, action_name, obj, extra=None):
    try:
        record_audit(request, org, action_name, obj, extra=extra)
    except Exception:  # noqa: BLE001
        logger.exception('audit failed')


def _no_store(response):
    response['Cache-Control'] = 'no-store'
    return response


# ------------------------------------------------------------------ mine / dashboard / billing

class MyGroupsView(APIView):
    permission_classes = [IsGroupAdminOrSuperAdmin]

    def get(self, request):
        if get_raw_role(request.user) == 'super_admin':
            pairs = [(g, 'super_admin') for g in SchoolGroup.objects.all()]
        else:
            pairs = [(m.group, m.role) for m in svc.memberships_for(request.user).order_by('group__name')]
        orgs_by_group = {}
        all_orgs = Organization.objects.filter(group__in=[g for g, _ in pairs], is_active=True).select_related(
            'school', 'subscription').order_by('name')
        for o in all_orgs:
            orgs_by_group.setdefault(o.group_id, []).append(o)
        counts = svc.student_counts([o.id for o in all_orgs])
        return Response({'groups': [{
            'id': str(g.id), 'name': g.name, 'slug': g.slug, 'role': role,
            'schools': [{**svc.school_summary(o, counts.get(o.id, 0)),
                         'subscription_status': svc._subscription_status(o)}
                        for o in orgs_by_group.get(g.id, [])],
        } for g, role in pairs]})


class GroupDashboardView(APIView):
    permission_classes = [IsGroupAdminOrSuperAdmin]

    def get(self, request, group_id):
        group, _role = resolve_group(request, group_id)
        return Response(svc.build_dashboard(group))


class GroupBillingView(APIView):
    permission_classes = [IsGroupAdminOrSuperAdmin]

    def get(self, request, group_id):
        group, _role = resolve_group(request, group_id)
        from .pricing_engine import valid_period
        period = request.query_params.get('period') or None
        if period is not None and not valid_period(period):
            return Response({'period': ['Use YYYY-MM, for example 2026-12.']}, status=400)
        return Response(svc.build_billing(group, period))


# ------------------------------------------------------------------ reports

class AnyFormatNegotiation(DefaultContentNegotiation):
    """`?format=csv|xlsx` is ours, not DRF's renderer override (which would 404)."""

    def filter_renderers(self, renderers_, format):
        return renderers_


class GroupReportView(APIView):
    permission_classes = [IsGroupAdminOrSuperAdmin]
    content_negotiation_class = AnyFormatNegotiation
    throttle_scope = 'report_export'

    KINDS = ('students', 'fees', 'attendance')
    FORMATS = {'json': None, 'csv': 'csv', 'xlsx': 'excel', 'excel': 'excel', 'pdf': 'pdf'}

    def get(self, request, group_id, kind):
        if kind not in self.KINDS:
            raise Http404
        group, role = resolve_group(request, group_id)
        if kind == 'students' and role == GroupMembership.VIEWER:
            raise PermissionDenied('The students report is available to group owners only.')
        fmt = request.query_params.get('format', 'json').lower()
        if fmt not in self.FORMATS:
            raise ValidationError({'format': 'format must be json, csv or xlsx'})
        orgs = list(svc.group_orgs(group))
        if kind == 'students':
            title, headers, rows = svc.report_students(orgs, owner=True)
        elif kind == 'fees':
            title, headers, rows = svc.report_fees(orgs)
        else:
            title, headers, rows = svc.report_attendance(orgs)

        if fmt == 'json':
            records = [dict(zip(headers, r)) for r in rows]
            paginator = PageNumberPagination()
            paginator.page_size_query_param = 'page_size'
            paginator.max_page_size = 200
            page = paginator.paginate_queryset(records, request, view=self)
            resp = paginator.get_paginated_response(page)
            resp.data['columns'] = headers
            return resp

        renderer_key = self.FORMATS[fmt]
        watermark = {}
        if request.query_params.get('watermark', '').lower() in ('1', 'true', 'yes'):
            watermark = renderers.clean_watermark(
                {'enabled': True, 'text': request.query_params.get('watermark_text', '')},
                school_name=group.name, user_name=request.user.get_full_name() or request.user.username)
        content = renderers.render(renderer_key, f'{group.name} - {title}', headers, rows, watermark)
        ctype, ext = renderers.CONTENT[renderer_key]
        _audit(request, None, 'export', group, extra={'kind': f'group_{kind}', 'format': fmt, 'rows': len(rows)})
        resp = HttpResponse(content, content_type=ctype)
        resp['Content-Disposition'] = f'attachment; filename="{group.slug}-{kind}-{date.today().isoformat()}.{ext}"'
        return resp


# ------------------------------------------------------------------ create a school in the group

class GroupSchoolCreateView(APIView):
    permission_classes = [IsGroupAdminOrSuperAdmin]

    def post(self, request, group_id):
        group, _role = resolve_group(request, group_id, owner_only=True)
        if not group.is_active:
            raise ValidationError({'detail': 'This group is not active.'})
        ser = SchoolCreateSerializer(data=request.data, context={'group': group})
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        username = d['admin_username'] or generate_username('school_admin', d['slug'])
        try:
            with transaction.atomic():  # school + admin + cloned config: all or nothing
                created = create_school_with_admin(
                    name=d['name'], slug=d['slug'], admin_username=username, admin_email=d['admin_email'],
                    phone=d['phone'], email=d['email'], group=group)
                org = created['organization']
                cloned = {}
                if d['clone']:
                    cloned = svc.clone_config(d['source'], org, d['clone'])
        except ValidationError as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {'detail': exc.detail}
            remap = {'email': 'admin_email', 'username': 'admin_username'}
            raise ValidationError({remap.get(k, k): v for k, v in detail.items()})
        except svc.CloneError as exc:
            raise ValidationError({'clone': str(exc)})
        # any other exception propagates (500 via the central handler) with the transaction rolled back

        _audit(request, org, 'create', org, extra={
            'created_in_group': str(group.id), 'group_name': group.name,
            'cloned_from': d['source'].slug if d['clone'] else '', 'cloned': cloned})
        org = Organization.objects.select_related('school', 'subscription').get(pk=org.pk)
        return _no_store(Response({
            'school': svc.school_summary(org, 0),
            'admin': {'username': created['user'].username, 'email': created['user'].email,
                      'password': created['password'], 'must_change_password': True,
                      'note': 'Shown once. Pass it on privately.'},
            'cloned': cloned,
        }, status=status.HTTP_201_CREATED))


# ------------------------------------------------------------------ super_admin management

class SchoolGroupViewSet(viewsets.ModelViewSet):
    """/tenants/groups/ - CRUD + attach/detach + members. super_admin only."""
    queryset = SchoolGroup.objects.all()
    serializer_class = SchoolGroupSerializer
    permission_classes = [IsSuperAdmin]

    def perform_create(self, serializer):
        group = serializer.save()
        _audit(self.request, None, 'create', group)

    def perform_update(self, serializer):
        group = serializer.save()
        _audit(self.request, None, 'update', group)

    def destroy(self, request, *args, **kwargs):
        group = self.get_object()
        if group.organizations.exists():
            raise ValidationError({'detail': 'Detach all schools first (or set is_active to false).'})
        _audit(request, None, 'delete', group)
        group.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _org(self, request):
        ser = AttachSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        org = Organization.objects.filter(slug=ser.validated_data['organization'].lower()).first()
        if org is None:
            raise ValidationError({'organization': 'No school with this slug.'})
        return org

    @action(detail=True, methods=['post'])
    def attach(self, request, pk=None):
        group = self.get_object()
        org = self._org(request)
        if org.group_id and org.group_id != group.id:
            raise ValidationError({'organization': 'This school already belongs to another group. Detach it first.'})
        if org.group_id != group.id:
            org.group = group
            org.save(update_fields=['group', 'updated_at'])
            _audit(request, org, 'group_attach', org, extra={'group': str(group.id), 'group_name': group.name})
        return Response(SchoolGroupSerializer(group).data)

    @action(detail=True, methods=['post'])
    def detach(self, request, pk=None):
        group = self.get_object()
        org = self._org(request)
        if org.group_id != group.id:
            raise ValidationError({'organization': 'This school is not in this group.'})
        org.group = None
        org.save(update_fields=['group', 'updated_at'])
        _audit(request, org, 'group_detach', org, extra={'group': str(group.id), 'group_name': group.name})
        return Response(SchoolGroupSerializer(group).data)

    @action(detail=True, methods=['get', 'post', 'delete'], url_path='members')
    def members(self, request, pk=None):
        group = self.get_object()
        if request.method == 'GET':
            rows = group.memberships.select_related('user__profile')
            return Response({'results': MemberSerializer(rows, many=True).data})
        if request.method == 'DELETE':
            return self._remove_member(request, group)
        return self._add_member(request, group)

    def _add_member(self, request, group):
        ser = MemberAddSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        credentials = None
        with transaction.atomic():
            if d.get('username'):
                user = User.objects.filter(username=d['username']).select_related('profile').first()
                profile = getattr(user, 'profile', None) if user else None
                if profile is None or profile.role != GROUP_ADMIN:
                    raise ValidationError({'username': 'No group administrator account with this username. '
                                                       'Send "new_user" to create one.'})
            else:
                nu = d['new_user']
                password = generate_password(14)
                username = nu.get('username') or generate_username(GROUP_ADMIN, group.slug)
                user = User.objects.create_user(
                    username=username, email=nu['email'], password=password,
                    first_name=nu.get('first_name', ''), last_name=nu.get('last_name', ''))
                profile = UserProfile(user=user, role=GROUP_ADMIN, organization=None, must_change_password=True)
                profile._skip_student_signal = True
                profile._skip_parent_signal = True
                profile.save()
                credentials = {'username': username, 'password': password, 'must_change_password': True,
                               'note': 'Shown once. Pass it on privately.'}
            membership, created = GroupMembership.objects.update_or_create(
                user=user, group=group, defaults={'role': d['role'], 'is_active': d['is_active']})
        _audit(request, None, 'group_member_add' if created else 'group_member_update', membership, extra={
            'group': str(group.id), 'username': user.username, 'role': membership.role,
            'is_active': membership.is_active, 'new_user': credentials is not None})
        body = {'membership': MemberSerializer(membership).data}
        if credentials:
            body['credentials'] = credentials
        return _no_store(Response(body, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK))

    def _remove_member(self, request, group):
        username = request.query_params.get('username') or (
            request.data.get('username') if hasattr(request.data, 'get') else None)
        if not username:
            raise ValidationError({'username': 'Send the username to remove (?username=).'})
        membership = group.memberships.filter(user__username=username).first()
        if membership is None:
            raise Http404
        _audit(request, None, 'group_member_remove', membership, extra={
            'group': str(group.id), 'username': username, 'role': membership.role})
        membership.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
