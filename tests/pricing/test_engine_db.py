"""Engine with the database: migration stability, feature flags, usage ledger (stub + absent)."""
from decimal import Decimal as D
import importlib

import pytest
from django.apps import apps

from tenants import features, pricing_engine
from tenants.features import FEATURE_KEYS, effective_features, organization_has_feature
from tenants.models import ModulePrice, NotificationTier, PricingConfig, Subscription, SubscriptionPlan
from tests.pricing.conftest import make_school

pytestmark = pytest.mark.django_db


def test_seeded_defaults_leave_quote_identical_to_today(full_plan):
    cfg = PricingConfig.get()
    assert (cfg.base_price_per_student_month, cfg.gst_rate, cfg.gst_cap) == (D('10'), D('0.18'), D('50'))
    assert not cfg.billing_enforced
    assert ModulePrice.objects.count() == 13 and not ModulePrice.objects.exclude(price_per_student_month=0).exists()
    assert set(NotificationTier.objects.values_list('key', flat=True)) == {'none', 'basic', 'standard', 'premium'}
    for n in (100, 300, 1000):
        org = make_school(f'mig-{n}', full_plan, students=0)
        q = pricing_engine.compute_quote(student_count=n, **{k: v for k, v in
            pricing_engine.load_context().items() if k in ('config', 'modules')})
        assert q['subtotal'] == D(n * 10) and q['gst_amount'] == min(D(n * 10) * D('0.18'), D(50)).quantize(D('0.01'))
        assert [l['kind'] for l in q['lines']] == ['base', 'gst']
    q = pricing_engine.quote(org)
    assert q['amount_payable'] == 0 and q['lines'][0]['kind'] == 'base'


def test_quote_org_changes_only_when_prices_edited(school):
    assert pricing_engine.quote(school)['subtotal'] == D('30.00')
    ModulePrice.objects.filter(feature_key='transport').update(price_per_student_month=D('2'))
    q = pricing_engine.quote(school)
    assert q['subtotal'] == D('36.00') and [l['key'] for l in q['lines'] if l['kind'] == 'module'] == ['transport']


def test_module_switched_off_for_school_is_not_charged(school):
    ModulePrice.objects.filter(feature_key__in=['transport', 'hr']).update(price_per_student_month=D('2'))
    sub = school.subscription
    sub.feature_overrides = {'hr': False}
    sub.save()
    keys = [l['key'] for l in pricing_engine.quote(school)['lines'] if l['kind'] == 'module']
    assert 'hr' not in keys and 'transport' in keys


def test_core_and_inactive_modules_never_charged(school):
    ModulePrice.objects.filter(feature_key='transport').update(price_per_student_month=D('5'), is_core=True)
    ModulePrice.objects.filter(feature_key='hr').update(price_per_student_month=D('5'), active=False)
    assert pricing_engine.quote(school)['subtotal'] == D('30.00')


def test_notification_tier_and_overage_with_stub_ledger(school, stub_ledger):
    sub = school.subscription
    sub.notification_tier = NotificationTier.objects.get(key='standard')   # 4/student, wa 3/student
    sub.save()
    stub_ledger(school, 'whatsapp', 20)            # allowance 3 x 3 = 9 -> 11 over x 0.35
    stub_ledger(school, 'whatsapp', 5, period='2026-11')   # other month ignored
    q = pricing_engine.quote(school, '2026-12')
    assert q['usage']['whatsapp']['used'] == 20
    over = [l for l in q['lines'] if l['kind'] == 'overage']
    assert len(over) == 1 and over[0]['amount'] == D('3.85')
    assert [l['kind'] for l in q['lines']][:2] == ['base', 'notification_tier']
    assert pricing_engine.quote(school, '2026-11')['usage']['whatsapp']['used'] == 5


def test_usage_ledger_missing_means_zero_usage(school, monkeypatch):
    monkeypatch.setattr(pricing_engine, 'get_usage_model', lambda: None)
    q = pricing_engine.quote(school, '2026-12')
    assert q['usage']['whatsapp']['used'] == 0 and q['total'] == D('35.40')


def test_real_ledger_lookup_degrades_when_app_has_no_model():
    if apps.is_installed('notifications') and 'usageledger' in apps.get_app_config('notifications').models:
        assert pricing_engine.get_usage_model() is not None
    else:
        assert pricing_engine.get_usage_model() is None


def test_channel_flags_need_the_notifications_module(full_plan):
    org = make_school('chan', full_plan)
    sub = org.subscription
    assert organization_has_feature(org, 'notify_voice')
    sub.feature_overrides = {'notifications': False}
    sub.save()
    assert not any(organization_has_feature(org, k) for k in ('notifications', 'notify_whatsapp', 'notify_sms', 'notify_voice'))
    assert effective_features(org)['notify_voice'] is False
    sub.feature_overrides = {'notifications': True, 'notify_voice': False}
    sub.save()
    assert organization_has_feature(org, 'notify_whatsapp') and not organization_has_feature(org, 'notify_voice')


def test_lapsed_subscription_blocks_new_keys(full_plan):
    org = make_school('lapsed', full_plan, status='suspended')
    assert not any(effective_features(org).values())


def test_default_features_include_new_keys():
    assert all(features.DEFAULT_FEATURES[k] for k in ('notifications', 'notify_whatsapp', 'notify_sms', 'notify_voice'))
    assert set(features.MODULE_KEYS) == set(FEATURE_KEYS) - set(features.NOTIFICATION_SUBKEYS)


def test_migration_backfills_only_schools_that_had_everything(db):
    mig = importlib.import_module('tenants.migrations.0009_seed_pricing_and_notification_features')
    old = {k: True for k in mig.OLD_KEYS}
    full = SubscriptionPlan.objects.create(name='F', slug='old-full', price=0, features=dict(old))
    partial = SubscriptionPlan.objects.create(name='P', slug='old-part', price=0, features={**old, 'hr': False})
    a = make_school('bf-a', full)
    b = make_school('bf-b', partial)
    c = make_school('bf-c', partial)
    c.subscription.feature_overrides = {'hr': True}   # has all through its own override
    c.subscription.save()
    mig.forwards(apps, None)
    for p in (full, partial):
        p.refresh_from_db()
    assert all(full.features[k] for k in mig.NEW_KEYS)
    assert not any(k in partial.features for k in mig.NEW_KEYS)
    for s in (a, b, c):
        s.subscription.refresh_from_db()
    assert organization_has_feature(a, 'notify_sms') and organization_has_feature(c, 'notifications')
    assert not organization_has_feature(b, 'notifications')
    assert pricing_engine.quote(a)['subtotal'] == D('0.00')  # no students: unchanged


def test_real_usage_ledger_feeds_the_quote_and_ignores_the_request_tenant(full_plan):
    """Contract check against the notification hub's real model (when shipped)."""
    from notifications.models_hub import UsageLedger
    from tenants.context import reset_current_organization_id, set_current_organization_id
    a, b = make_school('led-a', full_plan, 2), make_school('led-b', full_plan, 2)
    sub = a.subscription
    sub.notification_tier = NotificationTier.objects.get(key='basic')   # 1 whatsapp/student, 0.40 over
    sub.save()
    UsageLedger.objects.create(organization=a, period='2026-12', channel='whatsapp', event_type='fee_due', count=3)
    UsageLedger.objects.create(organization=a, period='2026-12', channel='whatsapp', event_type='absent', count=4)
    UsageLedger.objects.create(organization=b, period='2026-12', channel='whatsapp', event_type='absent', count=99)
    token = set_current_organization_id(b.id)   # a request scoped to ANOTHER school
    try:
        q = pricing_engine.quote(a, '2026-12')
    finally:
        reset_current_organization_id(token)
    assert q['usage']['whatsapp']['used'] == 7          # summed over event types, only school a
    assert q['usage']['whatsapp']['included'] == 2      # 2 students x 1
    over = [l for l in q['lines'] if l['kind'] == 'overage']
    assert [l['amount'] for l in over] == [D('2.00')]   # 5 x 0.40


def test_missing_ledger_table_degrades_to_zero_usage(school, monkeypatch):
    from django.db import OperationalError

    class Boom:
        class objects:
            @staticmethod
            def filter(**kw):
                raise OperationalError('no such table')
    monkeypatch.setattr(pricing_engine, 'get_usage_model', lambda: Boom)
    q = pricing_engine.quote(school, '2026-12')
    assert q['usage']['whatsapp']['used'] == 0 and q['total'] == D('35.40')
