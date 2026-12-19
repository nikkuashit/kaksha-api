"""Company console home numbers and search. Business facts only: counts and money, never a student's or parent's data."""
from datetime import timedelta

from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .capabilities import can
from .permissions import HasCapability

NEW_DAYS = 30
TRIAL_WARNING_DAYS = 7
SEARCH_MIN = 2
SEARCH_LIMIT = 8
SUBSCRIPTION_STATES = ('trial', 'active', 'suspended', 'cancelled', 'expired')


def school_numbers():
    from academics.models import Student
    from tenants.models import Organization, Subscription
    today = timezone.localdate()
    states = {s: 0 for s in SUBSCRIPTION_STATES}
    for row in Subscription.objects.values('status').annotate(n=Count('id')):
        states[row['status']] = row['n']
    total = Organization.objects.count()
    states['none'] = max(0, total - sum(states.values()))
    soon = (Subscription.objects.filter(status='trial', trial_end_date__gte=today,
                                        trial_end_date__lte=today + timedelta(days=TRIAL_WARNING_DAYS))
            .select_related('organization').order_by('trial_end_date')[:10])
    return {
        'total': total, 'active_schools': Organization.objects.filter(is_active=True).count(), 'by_state': states,
        'students': Student.all_objects.filter(deleted_at__isnull=True).count(),
        'new_last_30_days': Organization.objects.filter(created_at__gte=timezone.now() - timedelta(days=NEW_DAYS)).count(),
        'trials_ending_soon': [{'id': str(s.organization_id), 'name': s.organization.name, 'slug': s.organization.slug,
                                'ends': s.trial_end_date.isoformat()} for s in soon],
    }


def usage_numbers():
    from notifications.models_hub import UsageLedger, usage_period
    rows = (UsageLedger.all_objects.filter(period=usage_period()).values('channel')
            .annotate(messages=Sum('count'), cost=Sum('est_cost')))
    by_channel = {r['channel']: {'messages': r['messages'] or 0, 'cost': f"{(r['cost'] or 0):.2f}"} for r in rows}
    total = sum(float(v['cost']) for v in by_channel.values())
    return {'period': usage_period(), 'by_channel': by_channel, 'total_cost': f'{total:.2f}'}


def ticket_numbers():
    from .models import Ticket
    from .tickets import is_overdue
    active = list(Ticket.objects.filter(status__in=Ticket.ACTIVE))
    now = timezone.now()
    return {'open': sum(1 for t in active if t.status == 'open'), 'waiting_for_school': sum(1 for t in active if t.status == 'pending'),
            'unassigned': sum(1 for t in active if t.assignee_id is None), 'overdue': sum(1 for t in active if is_overdue(t, now)),
            'urgent': sum(1 for t in active if t.priority in ('urgent', 'high'))}


class OverviewView(APIView):
    """GET /platform/overview/: each block appears only if the person's role may see it."""
    permission_classes = [IsAuthenticated, HasCapability('me.read')]

    def get(self, request):
        out = {}
        if can(request.user, 'schools.read_basic'):
            out['schools'] = school_numbers()
        if can(request.user, 'usage.read'):
            out['usage'] = usage_numbers()
        if can(request.user, 'tickets.read'):
            out['tickets'] = ticket_numbers()
        return Response(out)


class SearchView(APIView):
    """GET /platform/search/?q= : schools by name, short name, contact email or city."""
    permission_classes = [IsAuthenticated, HasCapability('schools.read_basic')]

    def get(self, request):
        from tenants.models import Organization
        q = (request.query_params.get('q') or '').strip()
        if len(q) < SEARCH_MIN:
            return Response({'results': []})
        orgs = (Organization.objects.filter(Q(name__icontains=q) | Q(slug__icontains=q) | Q(email__icontains=q)
                                            | Q(city__icontains=q)).select_related('subscription').order_by('name')[:SEARCH_LIMIT])
        results = [{'type': 'school', 'id': str(o.id), 'title': o.name,
                    'subtitle': ', '.join(x for x in (o.city, o.slug) if x),
                    'href': f'/platform/schools/{o.id}'} for o in orgs]
        return Response({'results': results})
