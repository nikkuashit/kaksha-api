"""Message template map for the platform owner (mounted under /notifications/hub/templates/).

One row per event x channel x language, shared by every school (one Kaksha WhatsApp number / DLT entity). The owner
sees the exact text to register with the provider, pastes the provider's template id, and marks the row approved.
The TEXT itself is read-only here: it comes from ``texts.py`` so the code and the approved wording cannot drift
apart. Only approved, complete rows are ever sent (``templatemap.usable``).
"""
from django.utils import timezone
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import SUPER_ADMIN, get_role
from tenants.audit import record_audit

from ..models_hub import MessageTemplateMap
from . import templatemap
from .catalog import CATALOG

EDITABLE = ('provider_template_name', 'provider_template_id', 'dlt_template_id', 'approval_status', 'notes')
MAX_LEN = {'provider_template_name': 120, 'provider_template_id': 120, 'dlt_template_id': 60, 'notes': 2000}
STATUSES = {s for s, _ in MessageTemplateMap.STATUS_CHOICES}


class IsPlatformOwner(BasePermission):
    message = 'Only the platform owner can manage message templates.'

    def has_permission(self, request, view):
        return get_role(request.user) == SUPER_ADMIN


class _Base(APIView):
    permission_classes = [IsAuthenticated, IsPlatformOwner]
    throttle_scope = 'notify_hub'


def _needs(row):
    """What an approved row still lacks to be sendable (empty = nothing)."""
    if row.channel == 'sms' and not row.provider_template_id:
        return 'the SMS template id (the DLT-registered template)'
    if row.channel == 'whatsapp' and not (row.provider_template_id or row.provider_template_name):
        return 'the provider template id (for Twilio: the Content SID that starts with HX)'
    return ''


def _row(row):
    label = CATALOG[row.event_type].label if row.event_type in CATALOG else row.event_type
    return {
        'id': str(row.id), 'event_type': row.event_type, 'event_label': label, 'channel': row.channel,
        'language': row.language, 'approval_status': row.approval_status, 'category': row.category,
        'body': row.body, 'variables': row.variables or [],
        'provider_template_name': row.provider_template_name, 'provider_template_id': row.provider_template_id,
        'dlt_template_id': row.dlt_template_id, 'notes': row.notes,
        'sendable': templatemap.usable(row), 'submitted_at': row.submitted_at, 'approved_at': row.approved_at,
        'updated_at': row.updated_at,
    }


class _Page(PageNumberPagination):
    page_size = 60
    page_size_query_param = 'page_size'
    max_page_size = 200


class TemplateListView(_Base):
    """GET ?status=&channel=&language=&event_type=&search="""

    def get(self, request):
        qs = MessageTemplateMap.objects.all()
        for key in ('channel', 'language', 'event_type'):
            if request.query_params.get(key):
                qs = qs.filter(**{key: request.query_params[key]})
        wanted = request.query_params.get('status')
        if wanted in STATUSES:
            qs = qs.filter(approval_status=wanted)
        needle = (request.query_params.get('search') or '').strip()
        if needle:
            qs = qs.filter(event_type__icontains=needle) | qs.filter(body__icontains=needle)
        page = _Page()
        rows = page.paginate_queryset(qs.order_by('event_type', 'channel', 'language'), request)
        response = page.get_paginated_response([_row(r) for r in rows])
        response.data['summary'] = templatemap.approval_summary()
        return response


class TemplateDetailView(_Base):
    def patch(self, request, pk):
        row = MessageTemplateMap.objects.filter(pk=pk).first()
        if row is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        data = request.data
        unknown = [k for k in data if k not in EDITABLE]
        if unknown:
            return Response({'detail': f'Cannot change: {", ".join(sorted(unknown))}. The template text comes from the '
                                       'code so it cannot drift from what the provider approved.'},
                            status=status.HTTP_400_BAD_REQUEST)
        before = {f: getattr(row, f) for f in EDITABLE}
        for field in EDITABLE:
            if field not in data:
                continue
            value = str(data.get(field) or '').strip()
            if field == 'approval_status':
                if value not in STATUSES:
                    return Response({'approval_status': [f'Choose one of: {", ".join(sorted(STATUSES))}.']},
                                    status=status.HTTP_400_BAD_REQUEST)
            elif len(value) > MAX_LEN[field]:
                return Response({field: [f'At most {MAX_LEN[field]} characters.']}, status=status.HTTP_400_BAD_REQUEST)
            setattr(row, field, value)
        if row.approval_status == 'approved' and _needs(row):
            return Response({'approval_status': [f'Add {_needs(row)} before marking this template approved.']},
                            status=status.HTTP_400_BAD_REQUEST)
        now = timezone.now()
        if row.approval_status == 'submitted' and before['approval_status'] != 'submitted':
            row.submitted_at = now
        if row.approval_status == 'approved' and before['approval_status'] != 'approved':
            row.approved_at = now
        if row.approval_status != 'approved':
            row.approved_at = None
        row.save()
        after = {f: getattr(row, f) for f in EDITABLE}
        record_audit(request, getattr(request, 'organization', None), 'update',
                     ('notifications.MessageTemplateMap', str(row.pk), str(row)), before=before, after=after)
        return Response(_row(row))


class TemplateSyncView(_Base):
    """POST: create the missing rows from the code's catalog (new events, new languages). Never overwrites."""

    def post(self, request):
        out = templatemap.sync_from_catalog()
        record_audit(request, getattr(request, 'organization', None), 'update',
                     ('notifications.MessageTemplateMap', 'sync', 'sync from catalog'), extra=out)
        return Response({**out, 'summary': templatemap.approval_summary()})
