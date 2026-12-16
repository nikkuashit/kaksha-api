import pytest

from tenants.models import Organization, Subscription, SubscriptionPlan
from tenants.features import FEATURE_KEYS
from tests.bugfix.conftest import PASSWORD, anon_client, make_client, org_a, org_b  # noqa: F401
from tests.factories import StudentFactory


@pytest.fixture
def full_plan(db):
    return SubscriptionPlan.objects.create(name='Full', slug='full-plan', price=0,
                                           features={k: True for k in FEATURE_KEYS})


def make_school(slug, plan, students=0, status='active'):
    org = Organization.objects.create(name=slug.title(), slug=slug, email=f'{slug}@example.com')
    Subscription.objects.create(organization=org, plan=plan, status=status,
                                start_date='2026-01-01', end_date='2027-12-31')
    for _ in range(students):
        StudentFactory(organization=org, status='active')
    return org


@pytest.fixture
def school(full_plan):
    return make_school('pr-school', full_plan, students=3)


@pytest.fixture
def stub_ledger(monkeypatch):
    """A fake notifications.UsageLedger: call stub(org, 'whatsapp', 450) to add a row."""
    from types import SimpleNamespace
    from tenants import pricing_engine
    rows = []

    class Manager:
        def filter(self, organization_id__in, period):
            ids = set(organization_id__in)
            return [r for r in rows if r.organization_id in ids and r.period == period]

    model = SimpleNamespace(objects=Manager())
    monkeypatch.setattr(pricing_engine, 'get_usage_model', lambda: model)

    def add(org, channel, count, period='2026-12'):
        rows.append(SimpleNamespace(organization_id=org.id, channel=channel, count=count,
                                    period=period, est_cost=0))
    return add
