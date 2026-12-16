"""
Dynamic subscription pricing engine. See tenants/PRICING_ENGINE.md.

quote = students x (base + enabled non-core modules) + notification tier x students
        + usage overage - annual discount (+ minimum top-up) + GST (capped) (+ rounding)

`compute_quote` is PURE (no database): deterministic and Decimal-safe. The helpers below it
load the configuration, the school's subscription and the notification usage ledger.
Billing is not enforced yet: `amount_payable` stays 0 while PricingConfig.billing_enforced is
False, and `would_be_payable` always carries the real number.
"""
from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING
import re

ZERO = Decimal('0.00')
CENT = Decimal('0.01')
PERIOD_RE = re.compile(r'^\d{4}-(0[1-9]|1[0-2])$')

# Metered channels that carry an allowance + overage. in_app / push are unlimited and free.
METERED_CHANNELS = ('whatsapp', 'sms', 'voice')
FREE_CHANNELS = ('in_app', 'push')

DEFAULT_CONFIG = {
    'base_price_per_student_month': Decimal('10.00'),
    'gst_rate': Decimal('0.18'),
    'gst_cap': Decimal('50.00'),
    'currency': 'INR',
    'minimum_monthly': Decimal('0.00'),
    'annual_discount_percent': Decimal('0.00'),
    'rounding': 'none',
    'billing_enforced': False,
}


def money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def current_period(today=None) -> str:
    from django.utils import timezone
    d = today or timezone.localdate()
    return f'{d.year:04d}-{d.month:02d}'


def valid_period(value) -> bool:
    return bool(value) and bool(PERIOD_RE.match(str(value)))


def _line(kind, key, label, quantity, unit_price, amount, **extra):
    return {'kind': kind, 'key': key, 'label': label, 'quantity': quantity,
            'unit_price': unit_price, 'amount': money(amount), **extra}


def compute_quote(*, student_count, config=None, modules=(), tier=None, usage=None,
                  custom_price_per_student=None, notifications_enabled=True,
                  annual=False, period=None):
    """Return the itemised quote dict. Invariant: total == sum(line['amount'] for line in lines)
    where the GST and rounding lines are part of `lines`; `subtotal` excludes them."""
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    students = max(int(student_count or 0), 0)
    usage = usage or {}
    lines = []
    notes = []

    base = Decimal(cfg['base_price_per_student_month'])
    module_rows = [m for m in modules]
    tier_in_use = tier if (tier and notifications_enabled) else None
    if tier and not notifications_enabled:
        notes.append('notification_tier_ignored_module_off')

    if custom_price_per_student is not None:
        custom = Decimal(custom_price_per_student)
        lines.append(_line('custom_rate', 'custom', 'Agreed price per student', students, custom,
                           custom * students))
        per_student = custom
        notes.append('custom_price_replaces_base_modules_tier')
    else:
        lines.append(_line('base', 'base', 'Base price', students, base, base * students))
        per_student = base
        for m in module_rows:
            price = Decimal(m['price'])
            per_student += price
            if price:  # free modules are listed in `modules`, not as zero lines
                lines.append(_line('module', m['feature_key'], m['label'], students, price, price * students))
        if tier_in_use is not None:
            price = Decimal(tier_in_use['price_per_student_month'])
            per_student += price
            if price:
                lines.append(_line('notification_tier', tier_in_use['key'], tier_in_use['label'],
                                   students, price, price * students))

    # Usage: allowance = per-student allowance x students; overage is billed per unit.
    usage_rows = {}
    for ch in FREE_CHANNELS:
        usage_rows[ch] = {'used': int(usage.get(ch, 0)), 'included': None, 'overage_units': 0,
                          'overage_amount': ZERO, 'unlimited': True}
    allowance_field = {'whatsapp': 'whatsapp_included_per_student', 'sms': 'sms_included_per_student',
                       'voice': 'voice_minutes_included_per_student'}
    rate_field = {'whatsapp': 'whatsapp_overage_rate', 'sms': 'sms_overage_rate',
                  'voice': 'voice_overage_rate_per_minute'}
    channel_label = {'whatsapp': 'WhatsApp messages over allowance', 'sms': 'SMS over allowance',
                     'voice': 'Voice minutes over allowance'}
    for ch in METERED_CHANNELS:
        used = int(usage.get(ch, 0))
        included = (Decimal(tier[allowance_field[ch]]) * students) if tier else Decimal(0)
        rate = Decimal(tier[rate_field[ch]]) if tier else Decimal(0)
        over = max(Decimal(used) - included, Decimal(0))
        amount = money(over * rate)
        usage_rows[ch] = {'used': used, 'included': included.normalize() if included else Decimal(0),
                          'overage_units': over, 'rate': rate, 'overage_amount': amount,
                          'unlimited': False}
        if amount:
            lines.append(_line('overage', ch, channel_label[ch], over, rate, amount))

    subtotal = sum((l['amount'] for l in lines), ZERO)

    if annual and Decimal(cfg['annual_discount_percent']) > 0:
        recurring = sum((l['amount'] for l in lines if l['kind'] != 'overage'), ZERO)
        pct = Decimal(cfg['annual_discount_percent'])
        discount = money(recurring * pct / Decimal(100))
        if discount:
            lines.append(_line('annual_discount', 'annual_discount', 'Annual plan discount',
                               pct, None, -discount))
            subtotal -= discount

    minimum = Decimal(cfg['minimum_monthly'])
    if subtotal < minimum:
        topup = money(minimum - subtotal)
        lines.append(_line('minimum_adjustment', 'minimum', 'Minimum monthly charge', 1, minimum, topup))
        subtotal += topup
    subtotal = money(subtotal)

    gst = money(subtotal * Decimal(cfg['gst_rate']))
    cap = cfg['gst_cap']
    gst_capped = False
    if cap is not None and gst > Decimal(cap):
        gst = money(cap)
        gst_capped = True
    lines.append(_line('gst', 'gst', 'GST', Decimal(cfg['gst_rate']), None, gst, capped=gst_capped))

    total = subtotal + gst
    rounding = cfg['rounding']
    if rounding in ('nearest_rupee', 'up_rupee'):
        mode = ROUND_HALF_UP if rounding == 'nearest_rupee' else ROUND_CEILING
        rounded = total.quantize(Decimal('1'), rounding=mode)
        adj = money(rounded - total)
        if adj:
            lines.append(_line('rounding', 'rounding', 'Rounding', 1, None, adj))
            total = money(total + adj)

    enforced = bool(cfg['billing_enforced'])
    quote = {
        'period': period,
        'currency': cfg['currency'],
        'student_count': students,
        'billing_cycle': 'annual' if annual else 'monthly',
        'per_student_rate': money(per_student),
        'lines': lines,
        'subtotal': subtotal,
        'gst_rate': Decimal(cfg['gst_rate']),
        'gst_cap': None if cap is None else money(cap),
        'gst_amount': gst,
        'gst_capped': gst_capped,
        'total': total,
        'would_be_payable': total,
        'amount_payable': total if enforced else ZERO,
        'billing_enforced': enforced,
        'usage': usage_rows,
        'notes': notes,
    }
    if annual:
        quote['annual_equivalent'] = money(total * 12)
    return quote


def calculate_pricing_from_quote(q):
    """The legacy flat shape of tenants.pricing.calculate_pricing, plus `breakdown`."""
    return {
        'student_count': q['student_count'],
        'price_per_student': q['per_student_rate'],
        'subtotal': q['subtotal'],
        'gst_rate': q['gst_rate'],
        'gst_amount': q['gst_amount'],
        'max_gst': q['gst_cap'],
        'calculated_total': q['total'],
        'amount_payable': q['amount_payable'],
        'billing_enabled': q['billing_enforced'],
        'breakdown': q,
    }


# ------------------------------------------------------------------ data loading

def config_dict(cfg=None):
    from .models import PricingConfig
    cfg = cfg or PricingConfig.get()
    return {
        'base_price_per_student_month': cfg.base_price_per_student_month,
        'gst_rate': cfg.gst_rate,
        'gst_cap': cfg.gst_cap,
        'currency': cfg.currency,
        'minimum_monthly': cfg.minimum_monthly,
        'annual_discount_percent': cfg.annual_discount_percent,
        'rounding': cfg.rounding,
        'billing_enforced': cfg.billing_enforced,
    }


def tier_dict(tier):
    if tier is None:
        return None
    return {
        'key': tier.key, 'label': tier.label,
        'price_per_student_month': tier.price_per_student_month,
        'whatsapp_included_per_student': tier.whatsapp_included_per_student,
        'sms_included_per_student': tier.sms_included_per_student,
        'voice_minutes_included_per_student': tier.voice_minutes_included_per_student,
        'whatsapp_overage_rate': tier.whatsapp_overage_rate,
        'sms_overage_rate': tier.sms_overage_rate,
        'voice_overage_rate_per_minute': tier.voice_overage_rate_per_minute,
    }


def load_context():
    """Everything shared by many quotes, loaded once: config, priced modules, the 'none' tier."""
    from .models import ModulePrice, NotificationTier
    mods = [{'feature_key': m.feature_key, 'label': m.label, 'price': m.price_per_student_month}
            for m in ModulePrice.objects.filter(active=True, is_core=False)]
    none_tier = NotificationTier.objects.filter(key='none').first()
    return {'config': config_dict(), 'modules': mods, 'none_tier': tier_dict(none_tier)}


def get_usage_model():
    """notifications.UsageLedger, or None while the notification hub has not shipped it."""
    from django.apps import apps
    try:
        return apps.get_model('notifications', 'UsageLedger')
    except LookupError:
        return None


def usage_for(org_ids, period):
    """{org_id: {channel: count}} read from the notification usage ledger (zero if absent)."""
    result = {oid: {} for oid in org_ids}
    model = get_usage_model()
    if model is None or not org_ids:
        return result
    from django.db import DatabaseError, transaction
    try:
        # A savepoint, so a missing table (model shipped, migration not yet applied) cannot
        # poison an enclosing transaction: usage is then simply zero.
        with transaction.atomic():
            # `all_objects`: the default manager of tenant-scoped models filters by the request's
            # current school, which must not hide another school's usage from a platform admin.
            manager = getattr(model, 'all_objects', None) or model.objects
            rows = list(manager.filter(organization_id__in=list(org_ids), period=period))
    except DatabaseError:
        return result
    for row in rows:
        bucket = result.setdefault(row.organization_id, {})
        bucket[row.channel] = bucket.get(row.channel, 0) + int(row.count)
    return result


def active_student_counts(org_ids):
    from academics.models import Student
    from django.db.models import Count
    rows = (Student.all_objects.filter(organization_id__in=list(org_ids), status='active',
                                       deleted_at__isnull=True)
            .values('organization_id').annotate(n=Count('id')))
    return {r['organization_id']: r['n'] for r in rows}


def quote_organizations(orgs, period=None, annual=False):
    """{org_id: quote} for many schools with a fixed number of queries."""
    from .features import effective_features
    from .models import Subscription
    period = period or current_period()
    orgs = list(orgs)
    ids = [o.id for o in orgs]
    ctx = load_context()
    counts = active_student_counts(ids)
    usage = usage_for(ids, period)
    subs = {s.organization_id: s for s in Subscription.objects.filter(organization_id__in=ids)
            .select_related('plan', 'notification_tier')}
    out = {}
    for org in orgs:
        sub = subs.get(org.id)
        flags = effective_features(org, sub)
        mods = [m for m in ctx['modules'] if flags.get(m['feature_key'])]
        tier = tier_dict(sub.notification_tier) if sub and sub.notification_tier else ctx['none_tier']
        out[org.id] = compute_quote(
            student_count=counts.get(org.id, 0), config=ctx['config'], modules=mods, tier=tier,
            usage=usage.get(org.id, {}),
            custom_price_per_student=sub.custom_price_per_student if sub else None,
            notifications_enabled=bool(flags.get('notifications')) if sub else True,
            annual=annual, period=period)
    return out


def quote(organization, period=None, annual=False):
    """Quote for one Organization."""
    return quote_organizations([organization], period, annual)[organization.id]


def quote_inputs(*, student_count, module_keys=None, tier_key=None, custom_price_per_student=None,
                 usage=None, annual=False, period=None):
    """Quote for hypothetical inputs (preview calculator, signup page). `module_keys=None`
    means every priced module is on."""
    from .models import NotificationTier
    ctx = load_context()
    mods = [m for m in ctx['modules'] if module_keys is None or m['feature_key'] in set(module_keys)]
    tier = None
    if tier_key:
        tier = tier_dict(NotificationTier.objects.filter(key=tier_key).first())
    tier = tier or ctx['none_tier']
    return compute_quote(student_count=student_count, config=ctx['config'], modules=mods, tier=tier,
                         usage=usage or {}, custom_price_per_student=custom_price_per_student,
                         annual=annual, period=period or current_period())
