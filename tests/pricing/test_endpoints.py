"""Pricing endpoints: permissions, validation, audit, isolation, public list, signup, group rollup."""
from decimal import Decimal as D

import pytest

from tenants.models import AuditLog, ModulePrice, NotificationTier, PricingConfig
from tests.groups.conftest import make_group_user, seed_school, g1, g1a, g1b, group_client  # noqa: F401
from tests.pricing.conftest import make_school

pytestmark = pytest.mark.django_db


def d(x):
    """Money in JSON is a number: compare exactly via its text form."""
    return D(str(x))

ADMIN_ONLY = [
    ('get', '/tenants/pricing/config/'), ('patch', '/tenants/pricing/config/'),
    ('get', '/tenants/pricing/modules/'), ('post', '/tenants/pricing/modules/'),
    ('get', '/tenants/pricing/notification-tiers/'), ('post', '/tenants/pricing/notification-tiers/'),
    ('post', '/tenants/pricing/preview/'),
]


@pytest.mark.parametrize('method,url', ADMIN_ONLY)
def test_platform_endpoints_super_admin_only(make_client, org_a, anon_client, method, url):
    for client in (make_client(org_a, 'school_admin'), make_client(org_a, 'school_staff'), anon_client):
        assert getattr(client, method)(url, {}, format='json').status_code in (401, 403)
    assert getattr(make_client(org_a, 'super_admin'), method)(url, {}, format='json').status_code != 403


def test_config_roundtrip_validation_and_audit(make_client, org_a):
    sa = make_client(org_a, 'super_admin')
    r = sa.patch('/tenants/pricing/config/', {'base_price_per_student_month': '12.50', 'gst_cap': None,
                                              'annual_discount_percent': '10', 'rounding': 'up_rupee'}, format='json')
    assert r.status_code == 200 and d(r.data['base_price_per_student_month']) == D('12.50') and r.data['gst_cap'] is None
    cfg = PricingConfig.get()
    assert cfg.updated_by_id == sa.user.id
    row = AuditLog.objects.filter(model_name='tenants.PricingConfig').latest('created_at')
    assert row.action == 'update' and row.changes['after']['base_price_per_student_month'] == '12.50'
    for bad in ({'base_price_per_student_month': '-1'}, {'gst_rate': '0.9'}, {'annual_discount_percent': '95'},
                {'currency': 'RUPEES'}, {'minimum_monthly': '-5'}, {'gst_cap': '-1'}, {'rounding': 'floor'},
                {'base_price_per_student_month': '99999'}):
        assert sa.patch('/tenants/pricing/config/', bad, format='json').status_code == 400, bad


def test_billing_enforced_cannot_be_set_through_the_api(make_client, org_a):
    sa = make_client(org_a, 'super_admin')
    sa.patch('/tenants/pricing/config/', {'billing_enforced': True}, format='json')
    assert PricingConfig.get().billing_enforced is False


def test_module_crud_validation_and_audit(make_client, org_a):
    sa = make_client(org_a, 'super_admin')
    mod = ModulePrice.objects.get(feature_key='transport')
    r = sa.patch(f'/tenants/pricing/modules/{mod.id}/', {'price_per_student_month': '1.5'}, format='json')
    assert r.status_code == 200
    assert AuditLog.objects.filter(model_name='tenants.ModulePrice', action='update').exists()
    assert sa.patch(f'/tenants/pricing/modules/{mod.id}/', {'price_per_student_month': '-1'}, format='json').status_code == 400
    assert sa.patch(f'/tenants/pricing/modules/{mod.id}/', {'feature_key': 'notify_sms'}, format='json').status_code == 400
    dup = sa.post('/tenants/pricing/modules/', {'feature_key': 'transport', 'label': 'x'}, format='json')
    assert dup.status_code == 400
    assert sa.delete(f'/tenants/pricing/modules/{mod.id}/').status_code == 204
    new = sa.post('/tenants/pricing/modules/', {'feature_key': 'transport', 'label': 'Transport', 'price_per_student_month': '2'}, format='json')
    assert new.status_code == 201


def test_tier_crud_rules(make_client, org_a, school):
    sa = make_client(org_a, 'super_admin')
    body = {'key': 'gold', 'label': 'Gold', 'price_per_student_month': '9', 'whatsapp_included_per_student': '10',
            'sms_included_per_student': '5', 'voice_minutes_included_per_student': '1',
            'whatsapp_overage_rate': '0.3', 'sms_overage_rate': '0.2', 'voice_overage_rate_per_minute': '1'}
    r = sa.post('/tenants/pricing/notification-tiers/', body, format='json')
    assert r.status_code == 201
    assert sa.post('/tenants/pricing/notification-tiers/', {**body, 'key': 'g2', 'sms_overage_rate': '-1'}, format='json').status_code == 400
    assert sa.post('/tenants/pricing/notification-tiers/', {**body, 'key': 'g3', 'whatsapp_included_per_student': '-1'}, format='json').status_code == 400
    none = NotificationTier.objects.get(key='none')
    assert sa.delete(f'/tenants/pricing/notification-tiers/{none.id}/').status_code == 400
    assert sa.patch(f'/tenants/pricing/notification-tiers/{none.id}/', {'active': False}, format='json').status_code == 400
    sa.patch(f'/tenants/organizations/{school.id}/subscription-pricing/', {'notification_tier': 'gold'}, format='json')
    assert sa.delete(f'/tenants/pricing/notification-tiers/{r.data["id"]}/').status_code == 409
    free = sa.post('/tenants/pricing/notification-tiers/', {**body, 'key': 'tmp'}, format='json').data['id']
    assert sa.delete(f'/tenants/pricing/notification-tiers/{free}/').status_code == 204


def test_preview_matches_engine_golden(make_client, org_a):
    sa = make_client(org_a, 'super_admin')
    ModulePrice.objects.filter(feature_key='transport').update(price_per_student_month=D('2'))
    r = sa.post('/tenants/pricing/preview/', {'students': 100, 'modules': ['transport'], 'tier': 'standard',
                                              'usage': {'whatsapp': 450}}, format='json')
    assert r.status_code == 200
    q = r.data
    # 100 x (10 + 2 + 4) = 1600; overage 150 x 0.35 = 52.50; gst 18% of 1652.50 capped at 50
    assert d(q['subtotal']) == D('1652.50') and d(q['gst_amount']) == D('50.00') and d(q['total']) == D('1702.50')
    assert d(q['amount_payable']) == D('0.00') and d(q['would_be_payable']) == D('1702.50')
    assert sa.post('/tenants/pricing/preview/', {'students': -1}, format='json').status_code == 400
    assert sa.post('/tenants/pricing/preview/', {'students': 5, 'tier': 'nope'}, format='json').status_code == 400
    assert sa.post('/tenants/pricing/preview/', {'students': 5, 'custom_price_per_student': '-3'}, format='json').status_code == 400


def test_org_quote_permissions_and_period(make_client, org_a, school):
    url = f'/tenants/organizations/{school.id}/quote/'
    assert make_client(school, 'school_admin').get(url).status_code == 403
    sa = make_client(org_a, 'super_admin')
    r = sa.get(url + '?period=2026-12')
    assert r.status_code == 200 and r.data['period'] == '2026-12' and r.data['student_count'] == 3
    assert r.data['organization']['slug'] == school.slug and r.data['plan']['status'] == 'active'
    assert sa.get(url + '?period=2026-13').status_code == 400
    assert d(r.data['total']) == sum(d(l['amount']) for l in r.data['lines'])


def test_subscription_pricing_patch(make_client, org_a, school):
    sa = make_client(org_a, 'super_admin')
    url = f'/tenants/organizations/{school.id}/subscription-pricing/'
    r = sa.patch(url, {'notification_tier': 'basic', 'custom_price_per_student': '7'}, format='json')
    assert r.status_code == 200 and r.data['plan']['notification_tier']['key'] == 'basic'
    assert d(r.data['plan']['custom_price_per_student']) == D('7.00') and r.data['lines'][0]['kind'] == 'custom_rate'
    assert AuditLog.objects.filter(model_name='tenants.Subscription', changes__extra__pricing=True).exists()
    assert sa.patch(url, {'notification_tier': 'ghost'}, format='json').status_code == 400
    assert sa.patch(url, {'custom_price_per_student': '-1'}, format='json').status_code == 400
    assert sa.patch(url, {}, format='json').status_code == 400
    r = sa.patch(url, {'notification_tier': None, 'custom_price_per_student': None}, format='json')
    assert r.data['plan']['notification_tier'] is None and r.data['lines'][0]['kind'] == 'base'
    assert make_client(school, 'school_admin').patch(url, {'custom_price_per_student': '1'}, format='json').status_code == 403
    assert school.subscription.custom_price_per_student is None


def test_my_quote_school_admin_only_and_isolated(make_client, school, org_a):
    ok = make_client(school, 'school_admin').get('/tenants/my-organization/quote/')
    assert ok.status_code == 200 and ok.data['organization']['slug'] == school.slug
    assert make_client(school, 'school_staff').get('/tenants/my-organization/quote/').status_code == 403
    assert make_client(school, 'parent').get('/tenants/my-organization/quote/').status_code == 403
    # a school admin naming another school in the header never sees it
    other = make_client(school, 'school_admin', header_org=org_a)
    assert other.get('/tenants/my-organization/quote/').status_code == 403


def test_my_quote_sees_only_own_usage(make_client, full_plan, stub_ledger):
    a, b = make_school('iso-a', full_plan, 2), make_school('iso-b', full_plan, 2)
    stub_ledger(a, 'whatsapp', 111)
    stub_ledger(b, 'whatsapp', 999)
    r = make_client(a, 'school_admin').get('/tenants/my-organization/quote/?period=2026-12')
    assert r.data['usage']['whatsapp']['used'] == 111


def test_my_organization_pricing_keeps_legacy_shape_plus_breakdown(make_client, school):
    p = make_client(school, 'school_admin').get('/tenants/my-organization/').data['pricing']
    for k in ('student_count', 'price_per_student', 'subtotal', 'gst_rate', 'gst_amount', 'max_gst',
              'calculated_total', 'amount_payable', 'billing_enabled'):
        assert k in p
    assert d(p['subtotal']) == D('30.00') and d(p['gst_amount']) == D('5.40') and p['breakdown']['lines']
    assert d(p['amount_payable']) == D('0.00') and p['billing_enabled'] is False


def test_public_pricing_has_no_internal_fields(anon_client):
    r = anon_client.get('/tenants/pricing/public/')
    assert r.status_code == 200
    assert {t['key'] for t in r.data['tiers']} >= {'none', 'basic'}
    blob = str(r.data)
    for internal in ('updated_by', 'billing_enforced', 'is_core', 'sort_order', 'rounding', 'id'):
        assert internal not in {k for t in r.data['tiers'] for k in t} | {k for m in r.data['modules'] for k in m} | set(r.data)
    NotificationTier.objects.filter(key='basic').update(active=False)
    ModulePrice.objects.filter(feature_key='hr').update(active=False)
    r = anon_client.get('/tenants/pricing/public/')
    assert 'basic' not in {t['key'] for t in r.data['tiers']} and 'hr' not in {m['feature_key'] for m in r.data['modules']}


def test_public_quote_and_validation(anon_client):
    r = anon_client.get('/tenants/pricing/public/?students=100&tier=standard')
    assert d(r.data['quote']['subtotal']) == D('1400.00') and 'usage' not in r.data['quote']
    assert anon_client.get('/tenants/pricing/public/?students=x').status_code == 400
    assert anon_client.get('/tenants/pricing/public/?students=5&tier=basic').status_code == 200
    NotificationTier.objects.filter(key='basic').update(active=False)
    assert anon_client.get('/tenants/pricing/public/?students=5&tier=basic').status_code == 400


SIGNUP = {'first_name': 'A', 'last_name': 'B', 'email': 'new@example.com', 'username': 'newadmin',
          'password': 'Str0ng!Passw0rd#1', 'organization_name': 'New', 'slug': 'new-school',
          'school_name': 'New School', 'address_line1': 'x', 'city': 'c', 'state': 's', 'postal_code': '1'}


def test_signup_backward_compatible_and_with_tier(anon_client):
    r = anon_client.post('/tenants/signup/', SIGNUP, format='json')
    assert r.status_code == 201 and d(r.data['pricing']['amount_payable']) == D('0.00')
    from tenants.models import Subscription
    assert Subscription.objects.get(organization__slug='new-school').notification_tier is None
    r = anon_client.post('/tenants/signup/', {**SIGNUP, 'slug': 'tiered', 'username': 'u2', 'email': 'u2@example.com',
                                              'notification_tier': 'basic'}, format='json')
    assert r.status_code == 201
    assert Subscription.objects.get(organization__slug='tiered').notification_tier.key == 'basic'
    bad = anon_client.post('/tenants/signup/', {**SIGNUP, 'slug': 't3', 'username': 'u3', 'email': 'u3@example.com',
                                                'notification_tier': 'ghost'}, format='json')
    assert bad.status_code == 400


def test_group_billing_rollup_uses_engine(group_client, g1, g1a, g1b):
    from tenants.provisioning import create_trial_subscription
    for o in (g1a, g1b):
        create_trial_subscription(o)
    seed_school(g1a, 4)
    seed_school(g1b, 2)
    ModulePrice.objects.filter(feature_key='transport').update(price_per_student_month=D('1'))
    sa_sub = g1b.subscription
    sa_sub.custom_price_per_student = D('5')
    sa_sub.save()
    data = group_client(g1, 'owner').get(f'/groups/{g1.id}/billing/').json()
    by = {s['slug']: s for s in data['schools']}
    assert d(by['g1a']['subtotal']) == D('44.00') and d(by['g1b']['subtotal']) == D('10.00')   # 4 x 11 ; 2 x 5
    assert by['g1a']['breakdown']['lines'][0]['kind'] == 'base'
    t = data['total']
    assert d(t['calculated_total']) == sum(d(s['calculated_total']) for s in data['schools'])
    assert d(t['subtotal']) == D('54.00') and d(t['amount_payable']) == 0
    assert d(t['breakdown']['by_kind']['gst']) == d(t['gst_amount'])
    assert group_client(g1, 'owner').get(f'/groups/{g1.id}/billing/?period=bad').status_code == 400
