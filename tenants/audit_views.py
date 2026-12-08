"""Audit log API (school admin / super admin only)."""
import csv
import json

from django.db.models import Q
from django.http import HttpResponse
from django.utils.dateparse import parse_date
from rest_framework import serializers, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.renderers import BaseRenderer, JSONRenderer

from accounts.permissions import IsSchoolAdmin, get_group_access_for, is_super_admin

from .models import AuditLog

CSV_MAX_ROWS = 10_000
SIGN_IN_ACTIONS = ("login", "login_failed", "logout", "password_change")


class CSVRenderer(BaseRenderer):
    """Only here so `?format=csv` negotiates; the view builds the CSV response itself."""
    media_type = "text/csv"
    format = "csv"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return b""


class AuditLogSerializer(serializers.ModelSerializer):
    user_name = serializers.SerializerMethodField()
    user_username = serializers.SerializerMethodField()
    user_role = serializers.SerializerMethodField()
    object_type = serializers.CharField(source="model_name", read_only=True)

    class Meta:
        model = AuditLog
        fields = [
            "id", "created_at", "organization", "user", "user_name", "user_username", "user_role",
            "action", "object_type", "object_id", "object_repr", "changes",
            "ip_address", "user_agent", "request_id",
        ]
        read_only_fields = fields

    def get_user_name(self, obj):
        u = obj.user.user if obj.user_id else None
        return (u.get_full_name() or u.username) if u else ""

    def get_user_username(self, obj):
        return obj.user.user.username if obj.user_id else (obj.changes.get("extra") or {}).get("username", "")

    def get_user_role(self, obj):
        return obj.user.role if obj.user_id else ""


class AuditPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


def filter_audit_queryset(qs, params):
    if params.get("user"):
        qs = qs.filter(user_id=params["user"])
    if params.get("action"):
        qs = qs.filter(action__in=[a for a in params["action"].split(",") if a])
    object_type = params.get("object_type")
    if object_type:
        qs = qs.filter(model_name__iexact=object_type) if "." in object_type else qs.filter(model_name__iendswith="." + object_type)
    if params.get("object_id"):
        qs = qs.filter(object_id=params["object_id"])
    for key, lookup in (("date_from", "created_at__date__gte"), ("date_to", "created_at__date__lte")):
        if params.get(key):
            d = parse_date(params[key])
            if d is None:
                raise ValidationError({key: "Use YYYY-MM-DD."})
            qs = qs.filter(**{lookup: d})
    search = params.get("search")
    if search:
        qs = qs.filter(
            Q(object_repr__icontains=search) | Q(user__user__username__icontains=search)
            | Q(model_name__icontains=search) | Q(action__icontains=search)
            | Q(ip_address__icontains=search) | Q(request_id__icontains=search)
        )
    return qs


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    """GET /tenants/audit-log/ (list, ?format=csv export) and /tenants/audit-log/<id>/."""
    permission_classes = [IsSchoolAdmin]
    serializer_class = AuditLogSerializer
    pagination_class = AuditPagination
    renderer_classes = [JSONRenderer, CSVRenderer]

    def get_queryset(self):
        qs = AuditLog.objects.select_related("user__user")
        if is_super_admin(self.request.user):
            org = getattr(self.request, "organization", None)
            return qs.filter(organization=org) if org is not None else qs
        acting = get_group_access_for(self.request.user)
        if acting is not None:
            return qs.filter(organization_id=acting.organization_id)
        profile = getattr(self.request.user, "profile", None)
        org_id = getattr(profile, "organization_id", None)
        return qs.filter(organization_id=org_id) if org_id else qs.none()

    def list(self, request, *args, **kwargs):
        qs = filter_audit_queryset(self.get_queryset(), request.query_params)
        if request.accepted_renderer.format == "csv":
            return self._csv(qs)
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    def _csv(self, qs):
        if qs.count() > CSV_MAX_ROWS:
            raise ValidationError({
                "detail": f"Too many rows to export ({CSV_MAX_ROWS} maximum). Narrow the date range or filters."
            })
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="audit-log.csv"'
        w = csv.writer(resp)
        w.writerow(["time", "user", "action", "object_type", "object_id", "object", "ip_address",
                    "request_id", "changes"])
        for row in AuditLogSerializer(qs, many=True).data:
            w.writerow([_safe_cell(c) for c in (
                row["created_at"], row["user_username"], row["action"], row["object_type"],
                row["object_id"], row["object_repr"], row["ip_address"] or "", row["request_id"],
                json.dumps(row["changes"], ensure_ascii=False),
            )])
        return resp


def _safe_cell(value):
    """Neutralise spreadsheet formula injection."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s
