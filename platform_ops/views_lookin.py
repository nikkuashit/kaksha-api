"""Look-in access endpoints. Team side: start, see, end. School side: is anyone looking at us right now?"""
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsSchoolAdmin
from tenants.audit import record_audit
from tenants.mixins import require_organization
from tenants.models import Organization
from tenants.permissions import IsSameTenant

from . import lookin
from .models import LookInSession
from .permissions import HasCapability


def _json(s):
    return {'id': s.pk, 'school': {'id': str(s.organization_id), 'name': s.organization.name, 'slug': s.organization.slug},
            'reason': s.reason, 'started_at': s.started_at, 'expires_at': s.expires_at}


class StartView(APIView):
    """POST /platform/schools/<id>/look-in/ {reason}"""
    permission_classes = [IsAuthenticated, HasCapability('lookin.request')]

    def post(self, request, pk):
        org = Organization.objects.filter(pk=pk).first()
        if org is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        session, error = lookin.start(request.user, org, (request.data or {}).get('reason'))
        if error:
            return Response({'reason': [error]}, status=status.HTTP_400_BAD_REQUEST)
        # In the SCHOOL's own audit log, so the school can see it: who (by role), why, until when.
        record_audit(request, org, 'lookin_start', ('platform_ops.LookInSession', str(session.pk), org.name),
                     extra={'reason': session.reason, 'until': session.expires_at.isoformat()})
        return Response(_json(session), status=status.HTTP_201_CREATED)


class CurrentView(APIView):
    """GET /platform/look-in/ : my open look-in, or null. POST /platform/look-in/end/ ends it."""
    permission_classes = [IsAuthenticated, HasCapability('lookin.request')]

    def get(self, request):
        now = timezone.now()
        s = LookInSession.objects.select_related('organization').filter(
            member=request.user, ended_at__isnull=True, expires_at__gt=now).first()
        return Response({'session': _json(s) if s else None})


class EndView(APIView):
    permission_classes = [IsAuthenticated, HasCapability('lookin.request')]

    def post(self, request):
        ended = lookin.end(request.user)
        for s in ended:
            record_audit(request, s.organization, 'lookin_end', ('platform_ops.LookInSession', str(s.pk), s.organization.name))
        return Response({'ended': len(ended)})


class SchoolStatusView(APIView):
    """GET /support/look-in/ (a school administrator): is Kaksha support looking at this school right now, and why?
    Shown as a banner in the school console. Never says WHO beyond their role."""
    permission_classes = [IsAuthenticated, IsSameTenant, IsSchoolAdmin]

    def get(self, request):
        org = require_organization(request)
        now = timezone.now()
        rows = (LookInSession.objects.filter(organization=org, ended_at__isnull=True, expires_at__gt=now)
                .select_related('member'))
        from .capabilities import platform_role
        return Response({'results': [{'started_at': s.started_at, 'expires_at': s.expires_at, 'reason': s.reason,
                                      'by': 'Kaksha support' if platform_role(s.member) != 'owner' else 'Kaksha owner'}
                                     for s in rows]})
