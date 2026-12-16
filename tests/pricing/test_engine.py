"""Pure engine maths (no database): golden numbers and invariants."""
from decimal import Decimal as D

import pytest

from tenants.pricing import calculate_pricing
from tenants.pricing_engine import compute_quote, valid_period

TIER = {'key': 'standard', 'label': 'Standard', 'price_per_student_month': D('4'),
        'whatsapp_included_per_student': D('3'), 'sms_included_per_student': D('2'),
        'voice_minutes_included_per_student': D('0.1'), 'whatsapp_overage_rate': D('0.35'),
        'sms_overage_rate': D('0.22'), 'voice_overage_rate_per_minute': D('1.25')}
MODS = [{'feature_key': 'transport', 'label': 'Transport', 'price': D('2')},
        {'feature_key': 'hr', 'label': 'HR', 'price': D('3')}]


def kinds(q):
    return [l['kind'] for l in q['lines']]


def test_100_students_base_only_equals_today():
    q = compute_quote(student_count=100)
    assert q['subtotal'] == D('1000.00') and q['gst_amount'] == D('50.00') and q['gst_capped']
    assert q['total'] == D('1050.00') and q['amount_payable'] == 0 and q['would_be_payable'] == D('1050.00')


@pytest.mark.parametrize('n,subtotal,gst,total', [
    (0, '0.00', '0.00', '0.00'), (14, '140.00', '25.20', '165.20'),
    (100, '1000.00', '50.00', '1050.00'), (300, '3000.00', '50.00', '3050.00'),
    (1000, '10000.00', '50.00', '10050.00')])
def test_legacy_calculate_pricing_unchanged(n, subtotal, gst, total):
    p = calculate_pricing(n)
    assert (p['subtotal'], p['gst_amount'], p['calculated_total']) == (D(subtotal), D(gst), D(total))
    assert p['price_per_student'] == D('10.00') and p['max_gst'] == D('50.00')
    assert p['amount_payable'] == 0 and p['billing_enabled'] is False
    assert p['breakdown']['total'] == p['calculated_total']


def test_modules_and_tier_uncapped_gst():
    q = compute_quote(student_count=100, config={'gst_cap': None}, modules=MODS, tier=TIER)
    assert kinds(q) == ['base', 'module', 'module', 'notification_tier', 'gst']
    assert q['per_student_rate'] == D('19.00')
    assert q['subtotal'] == D('1900.00') and q['gst_amount'] == D('342.00') and q['total'] == D('2242.00')
    assert not q['gst_capped']


def test_overage_beyond_allowance_only():
    # allowance: 100 x 3 = 300 whatsapp, 100 x 2 = 200 sms, 100 x 0.1 = 10 voice minutes
    usage = {'whatsapp': 450, 'sms': 200, 'voice': 14, 'push': 9999, 'in_app': 5}
    q = compute_quote(student_count=100, config={'gst_cap': None}, tier=TIER, usage=usage)
    over = {l['key']: l for l in q['lines'] if l['kind'] == 'overage'}
    assert set(over) == {'whatsapp', 'voice'}          # sms exactly at allowance -> no charge
    assert over['whatsapp']['amount'] == D('52.50')    # 150 x 0.35
    assert over['voice']['amount'] == D('5.00')        # 4 x 1.25
    assert q['usage']['sms']['overage_units'] == 0 and q['usage']['push']['unlimited']
    assert q['subtotal'] == D('1000.00') + D('400.00') + D('57.50')


def test_custom_price_replaces_base_modules_tier_but_not_overage():
    q = compute_quote(student_count=100, modules=MODS, tier=TIER, custom_price_per_student=D('7'),
                      usage={'whatsapp': 301})
    assert kinds(q) == ['custom_rate', 'overage', 'gst']
    assert q['lines'][0]['amount'] == D('700.00') and q['lines'][1]['amount'] == D('0.35')


def test_tier_ignored_when_notifications_module_off():
    q = compute_quote(student_count=10, tier=TIER, notifications_enabled=False)
    assert 'notification_tier' not in kinds(q) and 'notification_tier_ignored_module_off' in q['notes']


def test_annual_discount_only_on_recurring_lines():
    q = compute_quote(student_count=100, config={'annual_discount_percent': D('10'), 'gst_cap': None},
                      tier=TIER, usage={'whatsapp': 400}, annual=True)
    disc = [l for l in q['lines'] if l['kind'] == 'annual_discount'][0]
    assert disc['amount'] == D('-140.00')               # 10% of 1000 + 400, not of overage 35.00
    assert q['annual_equivalent'] == q['total'] * 12
    monthly = compute_quote(student_count=100, config={'annual_discount_percent': D('10')})
    assert 'annual_discount' not in kinds(monthly)


def test_minimum_monthly_tops_up_before_gst():
    q = compute_quote(student_count=5, config={'minimum_monthly': D('100')})
    assert q['subtotal'] == D('100.00') and q['gst_amount'] == D('18.00') and q['total'] == D('118.00')


@pytest.mark.parametrize('mode,expected', [('none', '165.20'), ('nearest_rupee', '165.00'),
                                           ('up_rupee', '166.00')])
def test_rounding_rules_keep_total_equal_to_lines(mode, expected):
    q = compute_quote(student_count=14, config={'rounding': mode})
    assert q['total'] == D(expected)
    assert q['total'] == q['subtotal'] + sum(l['amount'] for l in q['lines'] if l['kind'] in ('gst', 'rounding'))


def test_billing_enforced_exposes_payable():
    q = compute_quote(student_count=100, config={'billing_enforced': True})
    assert q['amount_payable'] == q['total'] == D('1050.00') and q['billing_enforced']


@pytest.mark.parametrize('n', [0, 1, 7, 99, 250, 4000])
@pytest.mark.parametrize('annual', [False, True])
def test_invariants_total_is_sum_of_lines_and_never_negative(n, annual):
    cfg = {'annual_discount_percent': D('90'), 'minimum_monthly': D('0'), 'rounding': 'nearest_rupee'}
    q = compute_quote(student_count=n, config=cfg, modules=MODS, tier=TIER,
                      usage={'whatsapp': 12345, 'sms': 77, 'voice': 5}, annual=annual)
    assert q['total'] == sum((l['amount'] for l in q['lines']), D('0'))
    assert q['total'] >= 0 and q['subtotal'] >= 0
    assert q['total'] - q['gst_amount'] - sum(l['amount'] for l in q['lines'] if l['kind'] == 'rounding') == q['subtotal']


def test_negative_students_clamped_and_deterministic():
    assert compute_quote(student_count=-5)['total'] == 0
    assert compute_quote(student_count=33, modules=MODS, tier=TIER) == compute_quote(student_count=33, modules=MODS, tier=TIER)


def test_period_validation():
    assert valid_period('2026-12') and not valid_period('2026-13') and not valid_period('26-1') and not valid_period('')
