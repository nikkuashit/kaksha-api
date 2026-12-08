"""
Feature flags for add-on modules, gated per Organization via its
Subscription plan. Core modules (academics, fees, attendance, accounts)
are always available and are not part of this system - only the
optional "extra" modules built as separate apps are flag-gated.
"""

# Canonical list of gate-able feature keys. Keep this in sync with the
# `required_feature` attribute set on ViewSets in each app.
FEATURE_KEYS = [
    'transport',
    'hr',
    'library',
    'inventory',
    'visitors',
    'id_cards',
    'report_cards',
    'communications',
    'certificates',
    'workflows',
    'timetable',
    'reports',
]

# Default feature set for a brand-new organization's default plan -
# everything on, since there's no billing enforcement yet (see
# tenants/pricing.py) and no reason to silently lock out a school that
# hasn't explicitly chosen a restricted plan.
DEFAULT_FEATURES = {key: True for key in FEATURE_KEYS}

# Subscription statuses that switch every add-on module off.
BLOCKING_SUBSCRIPTION_STATUSES = ('expired', 'cancelled', 'suspended')


def organization_has_feature(organization, feature_key: str) -> bool:
    """
    True if `organization`'s active subscription plan includes
    `feature_key`. Fails OPEN (returns True) if the organization has no
    subscription at all yet - most orgs in this dev/early-access phase
    won't have gone through a real billing flow, and we don't want that
    to silently break every add-on module for them. A subscription whose status
    is expired, cancelled or suspended blocks every module.
    """
    if organization is None:
        return False

    from .models import Subscription
    subscription = Subscription.objects.filter(organization=organization).select_related('plan').first()
    if subscription is None:
        return True

    # A lapsed subscription blocks every add-on module.
    if subscription.status in BLOCKING_SUBSCRIPTION_STATUSES:
        return False

    overrides = subscription.feature_overrides or {}
    if feature_key in overrides:
        return bool(overrides[feature_key])

    plan = subscription.plan
    features = plan.features or {}
    return bool(features.get(feature_key, False))
