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
    # Notification hub (see notifications/ and tenants/PRICING_ENGINE.md). 'notifications' is the
    # module; the three paid channels below are sub-switches that only work while it is on.
    'notifications',
    'notify_whatsapp',
    'notify_sms',
    'notify_voice',
]

# Channel sub-keys of 'notifications': never effective unless the parent module is.
NOTIFICATION_SUBKEYS = ('notify_whatsapp', 'notify_sms', 'notify_voice')

# Keys that can carry a per-student module price (everything except the channel sub-switches,
# whose cost lives in the notification tier).
MODULE_KEYS = [key for key in FEATURE_KEYS if key not in NOTIFICATION_SUBKEYS]

# Default feature set for a brand-new organization's default plan -
# everything on, since there's no billing enforcement yet (see
# tenants/pricing.py) and no reason to silently lock out a school that
# hasn't explicitly chosen a restricted plan.
DEFAULT_FEATURES = {key: True for key in FEATURE_KEYS}

# Subscription statuses that switch every add-on module off.
BLOCKING_SUBSCRIPTION_STATUSES = ('expired', 'cancelled', 'suspended')


def _raw_flag(subscription, feature_key):
    """The plan flag for `feature_key`, unless the school has its own override."""
    overrides = subscription.feature_overrides or {}
    if feature_key in overrides:
        return bool(overrides[feature_key])
    return bool((subscription.plan.features or {}).get(feature_key, False))


_LOAD = object()


def effective_features(organization, subscription=_LOAD):
    """{feature_key: bool} for every key in FEATURE_KEYS, resolved with the same rules as
    `organization_has_feature` (open without a subscription, closed when lapsed, per-school
    overrides over the plan, channel sub-keys need 'notifications'). Pass `subscription`
    (an object or None) to avoid a query when the caller already loaded it."""
    if organization is None:
        return {key: False for key in FEATURE_KEYS}
    if subscription is _LOAD:
        from .models import Subscription
        subscription = Subscription.objects.filter(organization=organization).select_related('plan').first()
    if subscription is None:
        return {key: True for key in FEATURE_KEYS}
    if subscription.status in BLOCKING_SUBSCRIPTION_STATUSES:
        return {key: False for key in FEATURE_KEYS}
    flags = {key: _raw_flag(subscription, key) for key in FEATURE_KEYS}
    if not flags.get('notifications'):
        for key in NOTIFICATION_SUBKEYS:
            flags[key] = False
    return flags


def organization_has_feature(organization, feature_key: str) -> bool:
    """
    True if `organization`'s active subscription plan includes
    `feature_key`. Fails OPEN (returns True) if the organization has no
    subscription at all yet - most orgs in this dev/early-access phase
    won't have gone through a real billing flow, and we don't want that
    to silently break every add-on module for them. A subscription whose status
    is expired, cancelled or suspended blocks every module. The notification channel
    keys (notify_whatsapp / notify_sms / notify_voice) are also False whenever
    'notifications' itself is off.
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

    if feature_key in NOTIFICATION_SUBKEYS and not _raw_flag(subscription, 'notifications'):
        return False
    return _raw_flag(subscription, feature_key)


def apply_feature_overrides(subscription, incoming):
    """Set or (None) clear per-school switches on ``subscription``. Returns an error message, or None when saved.
    One rule set for both the school console and the company console."""
    if not isinstance(incoming, dict) or not incoming:
        return 'Send an object of feature flags.'
    unknown = [k for k in incoming if k not in FEATURE_KEYS]
    if unknown:
        return f'Unknown feature(s): {", ".join(sorted(map(str, unknown)))}'
    bad = [k for k, v in incoming.items() if v is not None and not isinstance(v, bool)]
    if bad:
        return f'Use true, false or null for: {", ".join(sorted(bad))}'
    overrides = dict(subscription.feature_overrides or {})
    for key, value in incoming.items():
        if value is None:
            overrides.pop(key, None)
        else:
            overrides[key] = value
    subscription.feature_overrides = overrides
    subscription.save(update_fields=['feature_overrides', 'updated_at'])
    return None
