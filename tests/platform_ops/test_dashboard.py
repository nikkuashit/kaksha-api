"""Owner dashboard: recurring revenue, churn and the monthly trend."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from tenants.models import Invoice, Subscription
from tests.platform_ops.test_accounts import paying_school
from tests.platform_ops.test_platform_console import ROLES, bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
URL = '/platform/dashboard/'


def test_empty_platform_has_zero_numbers(owner):
    Subscription.objects.all().delete()
    body = bearer(owner).get(URL).json()
    assert body['mrr'] == '0.00' and body['paying_schools'] == 0 and body['arpa'] == '0.00'
    assert body['churn']['rate_percent'] == 0 and len(body['trend']) == 6


def test_mrr_counts_only_active_schools_and_arr_is_twelve_months(owner, org_a, org_b):
    paying_school(org_a, 'active')
    paying_school(org_b, 'trial')
    body = bearer(owner).get(URL).json()
    assert body['paying_schools'] == Subscription.objects.filter(status='active').count()
    assert Decimal(body['arr']) == Decimal(body['mrr']) * 12


def test_churn_counts_schools_that_ended_recently(owner, org_a, org_b):
    paying_school(org_a, 'active')
    paying_school(org_b, 'cancelled')
    Subscription.objects.filter(organization=org_b).update(updated_at=timezone.now() - timedelta(days=3))
    body = bearer(owner).get(URL).json()
    assert body['churn']['schools'] >= 1 and body['churn']['rate_percent'] > 0
    Subscription.objects.filter(organization=org_b).update(updated_at=timezone.now() - timedelta(days=90))
    assert bearer(owner).get(URL).json()['churn']['schools'] == body['churn']['schools'] - 1


def test_trend_sums_paid_invoices_by_month(owner, org_a):
    sub = paying_school(org_a, 'active')
    today = timezone.localdate()
    Invoice.objects.create(subscription=sub, invoice_number='T-1', amount=100, tax_amount=0, total_amount=Decimal('100.00'), status='paid',
                           invoice_date=today, due_date=today, paid_date=today)
    body = bearer(owner).get(URL).json()
    assert body['trend'][-1]['month'] == today.strftime('%Y-%m')
    assert Decimal(body['trend'][-1]['received']) == Decimal('100.00') and body['trend'][-1]['invoices'] == 1


def test_only_the_owner_and_analysts_may_look(owner):
    assert bearer(owner).get(URL).status_code == 200
    for role in ROLES:
        code = bearer(make_member(role, f'm-{role}')).get(URL).status_code
        assert code == (200 if role == 'analyst' else 403), role
    assert bearer(make_member('analyst', 'x2')).post(URL, {}).status_code == 405
