"""The school's side of support (/support/tickets/): a school administrator asks, reads the answers, replies."""
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsSchoolAdmin
from tenants.audit import record_audit
from tenants.mixins import require_organization
from tenants.permissions import IsSameTenant

from . import tickets as rules
from .models import Ticket


def _mine(request):
    org = require_organization(request)
    return org, Ticket.objects.filter(organization=org)


def _row(t):
    return {'id': t.pk, 'number': t.number, 'subject': t.subject, 'category': t.category, 'status': t.status,
            'created_at': t.created_at, 'updated_at': t.updated_at}


def _message(m):
    return {'id': m.pk, 'kind': m.kind, 'author': m.author_name if m.kind == 'school' else 'Kaksha support',
            'body': m.body, 'created_at': m.created_at}


class _SchoolSupport(APIView):
    permission_classes = [IsAuthenticated, IsSameTenant, IsSchoolAdmin]
    throttle_scope = 'support_ticket'


class TicketsView(_SchoolSupport):
    def get(self, request):
        _, qs = _mine(request)
        return Response({'results': [_row(t) for t in qs[:100]]})

    def post(self, request):
        org, qs = _mine(request)
        data = request.data if hasattr(request.data, 'get') else {}
        subject = str(data.get('subject') or '').strip()
        body, err = rules.clean_body(data.get('body'))
        category = data.get('category') if data.get('category') in dict(Ticket.CATEGORY_CHOICES) else 'question'
        errors = {}
        if not subject or len(subject) > rules.SUBJECT_MAX:
            errors['subject'] = [f'Give your question a short title (up to {rules.SUBJECT_MAX} characters).']
        if err:
            errors['body'] = [err]
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        if qs.filter(status__in=Ticket.ACTIVE).count() >= rules.MAX_ACTIVE_PER_SCHOOL:
            return Response({'detail': 'You already have many open requests. Please wait for answers to those first.'},
                            status=status.HTTP_429_TOO_MANY_REQUESTS)
        user = request.user
        now = timezone.now()
        ticket = Ticket.objects.create(
            organization=org, requester=user, requester_name=user.get_full_name() or user.get_username(),
            requester_email=user.email, subject=subject, category=category, due_at=rules.due_at_for('normal', now))
        rules.add_message(ticket, 'school', body, user)
        record_audit(request, org, 'create', ('platform_ops.Ticket', str(ticket.pk), ticket.number))
        return Response({**_row(ticket), 'messages': [_message(m) for m in ticket.messages.all()]}, status=status.HTTP_201_CREATED)


class TicketDetailView(_SchoolSupport):
    def get(self, request, pk):
        _, qs = _mine(request)
        ticket = qs.filter(pk=pk).first()
        if ticket is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response({**_row(ticket), 'messages': [_message(m) for m in ticket.messages.exclude(kind='note')]})


class TicketReplyView(_SchoolSupport):
    def post(self, request, pk):
        _, qs = _mine(request)
        ticket = qs.filter(pk=pk).first()
        if ticket is None:
            return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        if ticket.status == 'closed':
            return Response({'detail': 'This request is closed. Please open a new one.'}, status=status.HTTP_400_BAD_REQUEST)
        body, err = rules.clean_body((request.data or {}).get('body'))
        if err:
            return Response({'body': [err]}, status=status.HTTP_400_BAD_REQUEST)
        rules.add_message(ticket, 'school', body, request.user)
        if ticket.status in ('pending', 'solved'):          # the school answered: the team has to look again
            Ticket.objects.filter(pk=ticket.pk).update(status='open', closed_at=None)
        ticket.refresh_from_db()
        return Response({**_row(ticket), 'messages': [_message(m) for m in ticket.messages.exclude(kind='note')]})
