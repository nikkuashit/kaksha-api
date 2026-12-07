"""
Shared tenant-provisioning helpers, used by both the super_admin-only
Organization onboarding flow (tenants/serializers.py
OrganizationCreateSerializer) and the public self-serve signup flow
(tenants/serializers.py SignupSerializer).
"""
from datetime import date, timedelta

from .models import SubscriptionPlan, Subscription
from .features import DEFAULT_FEATURES


def create_trial_subscription(organization, plan_slug=None):
    """
    Attach a 30-day trial subscription to `organization`. Defaults to the
    standard plan (all add-on modules enabled) unless `plan_slug` names an
    existing plan. Real per-student pricing (tenants/pricing.py) is
    independent of the plan's nominal `price` field - no payment gateway
    is integrated yet, so nothing is actually charged regardless of plan.
    """
    plan = None
    if plan_slug:
        plan = SubscriptionPlan.objects.filter(slug=plan_slug, is_active=True).first()

    if plan is None:
        plan, _ = SubscriptionPlan.objects.get_or_create(
            slug='standard-trial',
            defaults={
                'name': 'Standard (Trial)',
                'price': 0,
                'billing_period': 'monthly',
                'features': DEFAULT_FEATURES,
            }
        )

    today = date.today()
    return Subscription.objects.create(
        organization=organization,
        plan=plan,
        status='trial',
        trial_start_date=today,
        trial_end_date=today + timedelta(days=30),
        start_date=today,
        end_date=today + timedelta(days=30),
    )


def create_attendance_settings(organization, mode='daily'):
    """The school's AttendanceSettings row with its chosen mode ('daily' | 'period'); idempotent."""
    from academics.models import AttendanceSettings
    row, created = AttendanceSettings.all_objects.get_or_create(
        organization=organization, defaults={'mode': mode})
    if not created and row.mode != mode:
        row.mode = mode
        row.save(update_fields=['mode', 'updated_at'])
    return row
