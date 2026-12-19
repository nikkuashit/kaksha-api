"""The company team's side of support (/platform/tickets/)."""
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from tenants.audit import record_audit

from . import tickets as rules
from .capabilities import ASSIGNABLE_ROLES, platform_role
from .models import PlatformMember, Ticket
from .permissions import HasCapability

User = get_user_model()
PRIORITY_ORDER = {'urgent': 0, 'high': 1, 'normal': 2, 'low': 3}


class Page(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100


def _row(t, now=None):
    return {
        'id': t.pk, 'number': t.number, 'subject': t.subject, 'category': t.category, 'priority': t.priority,
        'status': t.status, 'school': t.organization.name, 'school_id': str(t.organization_id),
        'requester': t.requester_name, 'assignee': t.assignee.get_username() if t.assignee_id else None,
        'created_at': t.created_at, 'updated_at': t.updated_at, 'due_at': t.due_at,
        'first_response_at': t.first_response_at, 'overdue': rules.is_overdue(t, now),
    }


def _message(m):
    return {'id': m.pk, 'kind': m.kind, 'author': m.author_name, 'body': m.body, 'created_at': m.created_at}


class TicketListView(APIView):
    """GET /platform/tickets/?status=active|open|pending|solved|closed&priority=&assignee=me|none|<username>&q=&school="""
    permission_classes = [IsAuthenticated, HasCapability('tickets.read')]

    def get(self, request):
        q = request.query_params
        qs = Ticket.objects.select_related('organization', 'assignee')
        st = q.get('status')
        if st == 'active':
            qs = qs.filter(status__in=Ticket.ACTIVE)
        elif st in dict(Ticket.STATUS_CHOICES):
            qs = qs.filter(status=st)
        if q.get('priority') in dict(Ticket.PRIORITY_CHOICES):
            qs = qs.filter(priority=q['priority'])
        who = q.get('assignee')
        if who == 'me':
            qs = qs.filter(assignee=request.user)
        elif who == 'none':
            qs = qs.filter(assignee__isnull=True)
        elif who:
            qs = qs.filter(assignee__username=who)
        if q.get('school'):
            qs = qs.filter(organization_id=q['school'])
        if q.get('q'):
            text = q['q'].strip().lstrip('#').upper().removeprefix('T-').lstrip('0')
            cond = Q(subject__icontains=q['q']) | Q(organization__name__icontains=q['q'])
            if text.isdigit():
                cond |= Q(pk=int(text))
            qs = qs.filter(cond)
        page = Page()
        rows = page.paginate_queryset(qs.order_by('-updated_at'), request, view=self)
        now = timezone.now()
        return page.get_paginated_response([_row(t, now) for t in rows])


class TicketDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        cap = 'tickets.write' if self.request.method == 'PATCH' else 'tickets.read'
        return [IsAuthenticated(), HasCapability(cap)()]

    @staticmethod
    def _get(pk):
        return Ticket.objects.select_related('organization', 'assignee').filter(pk=pk).first()

    def get(self, request, pk):
        t = self._get(pk)
        if t is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response({**_row(t), 'requester_email': t.requester_email,
                         'messages': [_message(m) for m in t.messages.all()]})

    def patch(self, request, pk):
        t = self._get(pk)
        if t is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if hasattr(request.data, 'get') else {}
        before = {'status': t.status, 'priority': t.priority, 'assignee': t.assignee.get_username() if t.assignee_id else None}
        if 'status' in data:
            if data['status'] not in dict(Ticket.STATUS_CHOICES):
                return Response({'status': ['Choose open, pending, solved or closed.']}, status=status.HTTP_400_BAD_REQUEST)
            t.status = data['status']
            t.closed_at = timezone.now() if t.status in ('solved', 'closed') else None
        if 'priority' in data:
            if data['priority'] not in dict(Ticket.PRIORITY_CHOICES):
                return Response({'priority': ['Choose low, normal, high or urgent.']}, status=status.HTTP_400_BAD_REQUEST)
            t.priority = data['priority']
            if t.first_response_at is None:
                t.due_at = rules.due_at_for(t.priority, t.created_at)
        if 'assignee' in data:
            name = data['assignee']
            if name in (None, ''):
                t.assignee = None
            else:
                person = User.objects.filter(username=name, is_active=True).first()
                if person is None or platform_role(person) is None:
                    return Response({'assignee': ['Choose a member of the Kaksha team.']}, status=status.HTTP_400_BAD_REQUEST)
                t.assignee = person
        t.save()
        record_audit(request, t.organization, 'update', ('platform_ops.Ticket', str(t.pk), t.number), before=before,
                     after={'status': t.status, 'priority': t.priority, 'assignee': t.assignee.get_username() if t.assignee_id else None})
        return Response({**_row(t), 'requester_email': t.requester_email, 'messages': [_message(m) for m in t.messages.all()]})


class TicketMessageView(APIView):
    """POST {body, kind: 'reply'|'note'}: a reply goes to the school (and is e-mailed); a note stays inside the team."""
    permission_classes = [IsAuthenticated, HasCapability('tickets.write')]

    def post(self, request, pk):
        t = Ticket.objects.select_related('organization').filter(pk=pk).first()
        if t is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        data = request.data if hasattr(request.data, 'get') else {}
        body, err = rules.clean_body(data.get('body'))
        if err:
            return Response({'body': [err]}, status=status.HTTP_400_BAD_REQUEST)
        kind = 'note' if data.get('kind') == 'note' else 'staff'
        rules.add_message(t, kind, body, request.user)
        if kind == 'staff':
            update = {'status': 'pending' if t.status == 'open' else t.status}
            if t.first_response_at is None:
                update['first_response_at'] = timezone.now()
            Ticket.objects.filter(pk=t.pk).update(**update)
            rules.email_school_reply(t, body)
        record_audit(request, t.organization, 'update', ('platform_ops.Ticket', str(t.pk), t.number),
                     extra={'message_kind': kind})
        t.refresh_from_db()
        return Response({**_row(t), 'requester_email': t.requester_email, 'messages': [_message(m) for m in t.messages.all()]},
                        status=status.HTTP_201_CREATED)


class TeamForAssignView(APIView):
    """Who a ticket can be given to: the owner and the active team members."""
    permission_classes = [IsAuthenticated, HasCapability('tickets.read')]

    def get(self, request):
        people = [{'username': m.user.get_username(), 'name': m.user.get_full_name() or m.user.get_username(), 'role': m.role}
                  for m in PlatformMember.objects.filter(is_active=True, role__in=ASSIGNABLE_ROLES).select_related('user')]
        from .views import _owners
        people = [{'username': u.get_username(), 'name': u.get_full_name() or u.get_username(), 'role': 'owner'}
                  for u in _owners() if u.is_active] + people
        return Response({'results': people})
