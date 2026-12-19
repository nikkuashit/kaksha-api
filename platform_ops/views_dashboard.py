"""Owner dashboard: recurring revenue, growth and churn. Business numbers only (money and counts, never student data).

MRR is what active, paying schools would be billed for a month (the pricing engine's quote, before GST), so it is
meaningful even while billing enforcement is still off. Churn counts subscriptions that ended (cancelled or expired)
in the last 30 days, using the row's last change date (the subscription has no separate cancellation date).
"""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Sum
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from tenants import pricing_engine

from .permissions import HasCapability

WINDOW_DAYS = 30
TREND_MONTHS = 6
ENDED = ('cancelled', 'expired')


def _money(value):
    return f"{Decimal(value or 0):.2f}"


def _month_start(day, back):
    year, month = day.year, day.month - back
    while month <= 0:
        month += 12
        year -= 1
    return day.replace(year=year, month=month, day=1)


def mrr_numbers(subs):
    """-> (total, {sub_id: monthly}) for the given subscriptions."""
    quotes = pricing_engine.quote_organizations([s.organization for s in subs])
    each = {s.id: Decimal(str(quotes[s.organization_id]['total'])) for s in subs}
    return sum(each.values(), Decimal('0')), each


def build_dashboard(now=None):
    from tenants.models import Invoice, Subscription
    now = now or timezone.now()
    today = timezone.localdate(now)
    since = now - timedelta(days=WINDOW_DAYS)

    active = list(Subscription.objects.filter(status='active').select_related('organization'))
    mrr, monthly = mrr_numbers(active)
    new = [s for s in active if s.start_date and s.start_date >= (today - timedelta(days=WINDOW_DAYS))]
    new_mrr = sum((monthly[s.id] for s in new), Decimal('0'))

    ended = list(Subscription.objects.filter(status__in=ENDED, updated_at__gte=since).select_related('organization'))
    lost_mrr = sum((mrr_numbers(ended)[0],), Decimal('0')) if ended else Decimal('0')
    base = len(active) + len(ended)            # schools that were paying at the start of the window (approximately)
    churn_rate = round(100 * len(ended) / base, 1) if base else 0.0

    trials = Subscription.objects.filter(status='trial').count()
    converted = Subscription.objects.filter(status='active', trial_start_date__isnull=False, updated_at__gte=since).count()

    trend = []
    for back in range(TREND_MONTHS - 1, -1, -1):
        start = _month_start(today, back)
        end = _month_start(today, back - 1) if back else today + timedelta(days=1)
        got = Invoice.objects.filter(status='paid', paid_date__gte=start, paid_date__lt=end).aggregate(
            total=Sum('total_amount'), n=Count('id'))
        trend.append({'month': start.strftime('%Y-%m'), 'received': _money(got['total']), 'invoices': got['n']})

    return {
        'mrr': _money(mrr), 'arr': _money(mrr * 12), 'paying_schools': len(active),
        'arpa': _money(mrr / len(active)) if active else '0.00',
        'new': {'schools': len(new), 'mrr': _money(new_mrr)},
        'churn': {'schools': len(ended), 'mrr': _money(lost_mrr), 'rate_percent': churn_rate, 'window_days': WINDOW_DAYS},
        'net_new_mrr': _money(new_mrr - lost_mrr),
        'trials': {'open': trials, 'converted_last_30_days': converted},
        'billing_enforced': _billing_on(),
        'trend': trend,
    }


def _billing_on():
    from tenants.models import PricingConfig
    return PricingConfig.get().billing_enforced


class DashboardView(APIView):
    """GET /platform/dashboard/ (capability dashboards.read: the owner and analysts)."""
    permission_classes = [IsAuthenticated, HasCapability('dashboards.read')]

    def get(self, request):
        return Response(build_dashboard())
