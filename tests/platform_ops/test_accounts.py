"""Accounts tools: subscriptions, GST invoices, payments, revenue, usage against cost, and the billing switch."""
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from accounts.models import UserProfile
from notifications.models_hub import record_usage
from platform_ops import invoicing
from tenants.models import AuditLog, Invoice, Organization, PricingConfig, Subscription, SubscriptionPlan
from tests.identity.pdfutil import content
from tests.platform_ops.test_platform_console import ROLES, bearer, make_member, owner  # noqa: F401

pytestmark = pytest.mark.django_db
INV = '/platform/invoices/'


@pytest.fixture(autouse=True)
def email(settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.COMPANY_NAME, settings.COMPANY_STATE, settings.COMPANY_GSTIN = 'Curiosity Desk', '', '22ABCDE1234F1Z5'


@pytest.fixture
def acc():
    return make_member('accounts', 'acc')


def paying_school(org, status='active', students=1):
    """A school with a plan and some students, so its monthly quote is above zero."""
    from tests.bugfix.money_helpers import make_fee
    make_fee(org)
    plan = SubscriptionPlan.objects.first() or SubscriptionPlan.objects.create(name='Std', slug='std', price=0)
    today = timezone.localdate()
    return Subscription.objects.create(organization=org, plan=plan, status=status, start_date=today, end_date=today + timedelta(days=365))


def make(client, org, **kw):
    return client.post(INV, {'school_id': str(org.id), **kw}, format='json')


# ------------------------------------------------------------------ numbering and maths


def test_numbers_follow_the_indian_financial_year():
    assert invoicing.financial_year(date(2027, 3, 31)) == '2026-27' and invoicing.financial_year(date(2027, 4, 1)) == '2027-28'
    assert invoicing.next_number(date(2026, 12, 20)) == 'KSK/2026-27/0001'


def test_an_invoice_copies_the_quote_and_numbers_count_up(owner, org_a, org_b):
    sub_a, sub_b = paying_school(org_a), paying_school(org_b)
    c = bearer(owner)
    a, b = make(c, org_a), make(c, org_b)
    assert a.status_code == 201 and b.status_code == 201
    first, second = a.json(), b.json()
    assert first['number'].endswith('/0001') and second['number'].endswith('/0002') and first['number'].startswith('KSK/')
    q = __import__('tenants.pricing_engine', fromlist=['quote']).quote(org_a)
    assert Decimal(first['amount']) == q['subtotal'] and Decimal(first['tax']) == q['gst_amount'] and Decimal(first['total']) == q['total']
    assert first['status'] == 'pending' and first['period'] == timezone.localdate().strftime('%Y-%m')
    assert Decimal(first['amount']) + Decimal(first['tax']) == Decimal(first['total'])
    assert first['lines'] and all(isinstance(l['amount'], str) for l in first['lines'])
    assert sub_a and sub_b


def test_an_issued_invoice_does_not_change_when_prices_change(owner, org_a):
    paying_school(org_a)
    inv = make(bearer(owner), org_a).json()
    cfg = PricingConfig.get()
    cfg.base_price_per_student_month = Decimal('999.00')
    cfg.save()
    again = bearer(owner).get(f'{INV}{inv["id"]}/').json()
    assert again['total'] == inv['total'] and again['lines'] == inv['lines']


def test_refusals_unknown_school_no_plan_zero_quote_bad_period_and_duplicates(owner, org_a, org_b):
    c = bearer(owner)
    assert c.post(INV, {'school_id': 'nope'}, format='json').status_code == 400
    assert make(c, org_b).status_code == 400                                       # no plan
    paying_school(org_a)
    assert make(c, org_a, period='December').status_code == 400
    first = make(c, org_a, period='2026-11')
    assert first.status_code == 201 and make(c, org_a, period='2026-11').status_code == 409
    Subscription.objects.filter(organization=org_a).update(custom_price_per_student=Decimal('0'))
    PricingConfig.objects.update_or_create(pk=1, defaults={'base_price_per_student_month': 0, 'minimum_monthly': 0})
    zero = make(c, org_a, period='2026-10')
    assert zero.status_code == 400 and 'zero' in zero.json()['detail']


def test_a_cancelled_invoice_frees_the_month_for_a_new_one(owner, org_a):
    paying_school(org_a)
    c = bearer(owner)
    first = make(c, org_a, period='2026-11').json()
    assert c.patch(f'{INV}{first["id"]}/', {'action': 'cancel'}, format='json').json()['status'] == 'cancelled'
    assert make(c, org_a, period='2026-11').status_code == 201


# ------------------------------------------------------------------ paying and final states


def test_paying_records_how_and_is_final(owner, org_a):
    paying_school(org_a)
    c = bearer(owner)
    inv = make(c, org_a).json()
    r = c.patch(f'{INV}{inv["id"]}/', {'action': 'paid', 'payment_method': 'UPI', 'transaction_id': 'UTR123', 'paid_date': '2026-12-20'}, format='json')
    assert r.status_code == 200 and r.json()['status'] == 'paid' and r.json()['paid_date'] == '2026-12-20'
    assert r.json()['payment_method'] == 'UPI' and r.json()['transaction_id'] == 'UTR123'
    assert c.patch(f'{INV}{inv["id"]}/', {'action': 'paid'}, format='json').status_code == 409
    assert c.patch(f'{INV}{inv["id"]}/', {'action': 'cancel'}, format='json').status_code == 409
    assert c.patch(f'{INV}{inv["id"]}/', {'action': 'paid', 'paid_date': 'x'}, format='json').status_code in (400, 409)
    assert c.patch(f'{INV}{inv["id"]}/', {'action': 'bogus'}, format='json').status_code == 400


def test_a_cancelled_invoice_cannot_be_paid_and_the_school_log_records_changes(owner, org_a):
    paying_school(org_a)
    c = bearer(owner)
    inv = make(c, org_a).json()
    c.patch(f'{INV}{inv["id"]}/', {'action': 'cancel'}, format='json')
    assert c.patch(f'{INV}{inv["id"]}/', {'action': 'paid'}, format='json').status_code == 409
    assert AuditLog.objects.filter(organization=org_a, model_name='tenants.Invoice', action__in=('create', 'update')).count() == 2


def test_overdue_is_computed_filtered_and_stored_by_the_nightly_command(owner, org_a):
    paying_school(org_a)
    c = bearer(owner)
    inv = make(c, org_a).json()
    Invoice.objects.update(due_date=timezone.localdate() - timedelta(days=3))
    row = c.get(INV).json()['results'][0]
    assert row['overdue'] is True and row['status'] == 'pending'
    assert [r['id'] for r in c.get(INV + '?status=overdue').json()['results']] == [inv['id']]
    out = StringIO()
    call_command('mark_overdue_invoices', stdout=out)
    assert '1 invoice(s) marked overdue' in out.getvalue() and Invoice.objects.get().status == 'overdue'
    assert c.get(INV + '?status=overdue').json()['count'] == 1


def test_list_filters_and_search(owner, org_a, org_b):
    paying_school(org_a), paying_school(org_b)
    c = bearer(owner)
    make(c, org_a, period='2026-11'), make(c, org_b, period='2026-12')
    ids = lambda qs: c.get(INV + qs).json()['count']   # noqa: E731
    assert ids('') == 2 and ids(f'?school={org_a.id}') == 1 and ids('?q=KSK') == 2 and ids(f'?q={org_b.name[:6]}') >= 1
    assert ids('?status=paid') == 0 and ids('?status=pending') == 2
    assert ids('?date_from=2999-01-01') == 0


# ------------------------------------------------------------------ PDF and email


def test_the_pdf_has_the_number_the_school_and_the_gst_split(owner, org_a, settings):
    paying_school(org_a)
    Organization.objects.filter(pk=org_a.pk).update(state='Chhattisgarh')
    inv = make(bearer(owner), org_a).json()
    r = bearer(owner).get(f'{INV}{inv["id"]}/pdf/')
    assert r.status_code == 200 and r['Content-Type'] == 'application/pdf' and r.content.startswith(b'%PDF')
    text = content(r.content)
    assert inv['number'].encode() in text and org_a.name.encode() in text and b'22ABCDE1234F1Z5' in text and b'GST @ 18%' in text
    settings.COMPANY_STATE = 'Chhattisgarh'
    assert b'CGST' in content(bearer(owner).get(f'{INV}{inv["id"]}/pdf/').content)
    settings.COMPANY_STATE = 'Maharashtra'
    assert b'IGST' in content(bearer(owner).get(f'{INV}{inv["id"]}/pdf/').content)


def test_the_gst_halves_add_up_to_the_tax(org_a):
    sub = paying_school(org_a)
    inv = Invoice.objects.create(subscription=sub, invoice_number='KSK/T/1', amount=Decimal('100.00'), tax_amount=Decimal('9.01'),
                                 total_amount=Decimal('109.01'), invoice_date=date.today(), due_date=date.today())
    from django.test import override_settings
    with override_settings(COMPANY_STATE='Chhattisgarh'):
        parts = invoicing.gst_split(inv, 'chhattisgarh')
    assert [p[0] for p in parts] == ['CGST', 'SGST'] and sum(p[1] for p in parts) == Decimal('9.01')


def test_sending_emails_the_pdf_to_the_schools_admins(owner, org_a, make_client):
    paying_school(org_a)
    admin = make_client(org_a, 'school_admin')
    inv = make(bearer(owner), org_a).json()
    r = bearer(owner).post(f'{INV}{inv["id"]}/send/')
    assert r.status_code == 200 and r.json()['sent_to'] >= 1
    msg = mail.outbox[-1]
    assert admin.user.email in msg.to and inv['number'] in msg.subject
    assert msg.attachments[0][0].endswith('.pdf') and msg.attachments[0][2] == 'application/pdf'
    bearer(owner).patch(f'{INV}{inv["id"]}/', {'action': 'cancel'}, format='json')
    assert bearer(owner).post(f'{INV}{inv["id"]}/send/').status_code == 409


# ------------------------------------------------------------------ who can see what


def test_accounts_and_the_owner_work_invoices_others_do_not(owner, org_a, make_client):
    paying_school(org_a)
    inv = make(bearer(owner), org_a).json()
    for role in ('sales', 'support', 'analyst'):
        c = bearer(make_member(role, f'{role}-ac'))
        assert c.get(INV).status_code == 403 and c.get('/platform/subscriptions/').status_code == 403
        assert c.get(f'{INV}{inv["id"]}/pdf/').status_code == 403 and make(c, org_a).status_code == 403
    assert bearer(make_member('accounts', 'acc2')).get(INV).status_code == 200
    assert make_client(org_a, 'school_admin').get(INV).status_code == 403


def test_the_subscriptions_list_shows_plan_students_and_monthly_amount(owner, org_a):
    paying_school(org_a)
    c = bearer(owner)
    make(c, org_a)
    body = c.get('/platform/subscriptions/?q=' + org_a.name[:6]).json()
    row = next(r for r in body['results'] if r['school_id'] == str(org_a.id))
    assert row['students'] >= 1 and Decimal(row['monthly']) > 0 and row['last_invoice']['status'] == 'pending'
    assert body['billing_enforced'] is False
    assert c.get('/platform/subscriptions/?state=trial').json()['count'] == 0


# ------------------------------------------------------------------ reports


def test_revenue_by_month_for_a_financial_year_with_gst_and_what_is_owed(owner, org_a, org_b):
    paying_school(org_a), paying_school(org_b)
    c = bearer(owner)
    a = make(c, org_a, period='2026-11').json()
    make(c, org_b, period='2026-11')
    c.patch(f'{INV}{a["id"]}/', {'action': 'paid', 'paid_date': '2026-12-05', 'payment_method': 'Bank'}, format='json')
    body = c.get('/platform/reports/revenue/?year=2026-27').json()
    assert body['year'] == '2026-27' and [m['month'] for m in body['months']] == ['2026-12'] and body['months'][0]['invoices'] == 1
    assert Decimal(body['totals']['received']) == Decimal(a['total']) and Decimal(body['totals']['gst_collected']) == Decimal(a['tax'])
    assert Decimal(body['totals']['outstanding']) > 0
    assert c.get('/platform/reports/revenue/?year=2025-26').json()['months'] == []
    assert c.get('/platform/reports/revenue/?year=garbage').status_code == 200


def test_the_revenue_csv_downloads_with_a_header_and_a_total_row(owner, org_a):
    paying_school(org_a)
    c = bearer(owner)
    inv = make(c, org_a).json()
    c.patch(f'{INV}{inv["id"]}/', {'action': 'paid', 'paid_date': timezone.localdate().isoformat()}, format='json')
    r = c.get(f'/platform/reports/revenue/?year={invoicing.financial_year(timezone.localdate())}&export=csv')
    assert r['Content-Type'].startswith('text/csv') and 'attachment' in r['Content-Disposition']
    lines = r.content.decode().strip().splitlines()
    assert lines[0].startswith('Month,Invoices') and lines[-1].startswith('Total received')


def test_the_finance_reports_are_for_accounts_the_analyst_and_the_owner(owner):
    for role, ok in (('accounts', True), ('analyst', True), ('sales', False), ('support', False)):
        assert (bearer(make_member(role, f'{role}-rp')).get('/platform/reports/revenue/').status_code == 200) is ok, role


def test_usage_against_cost_shows_what_we_spent_and_what_we_billed(owner, org_a):
    paying_school(org_a)
    c = bearer(owner)
    inv = make(c, org_a).json()
    record_usage(org_a, 'whatsapp', 'fee_due_soon', cost='4.00', count=10)
    record_usage(org_a, 'sms', 'fee_due_soon', cost='1.00', count=5)
    body = c.get('/platform/usage-cost/').json()
    row = next(r for r in body['results'] if r['school_id'] == str(org_a.id))
    assert row['messages'] == 15 and row['cost'] == '5.00' and row['by_channel']['whatsapp']['cost'] == '4.00'
    assert row['billed'] == inv['amount'] and Decimal(row['margin']) == Decimal(inv['amount']) - Decimal('5.00')
    assert body['total_cost'] == '5.00'
    assert c.get('/platform/usage-cost/?period=nope').status_code == 400


# ------------------------------------------------------------------ the billing switch


def test_only_the_owner_sees_or_flips_the_billing_switch(owner, org_a):
    for role in ROLES:
        c = bearer(make_member(role, f'{role}-bl'))
        assert c.get('/platform/billing/').status_code == 403 and c.patch('/platform/billing/', {'enforced': True}, format='json').status_code == 403
    assert bearer(owner).get('/platform/billing/').status_code == 200


def test_the_preview_says_what_schools_would_be_charged(owner, org_a):
    paying_school(org_a)
    body = bearer(owner).get('/platform/billing/').json()
    assert body['enforced'] is False and body['paying_schools'] >= 1 and Decimal(body['monthly_total']) > 0
    assert body['gst_rate'] == '0.1800'


def test_switching_billing_on_needs_a_confirmation_and_some_school_to_charge(owner, org_a):
    c = bearer(owner)
    assert c.patch('/platform/billing/', {'enforced': True, 'confirm': True}, format='json').status_code == 400       # nobody pays yet
    paying_school(org_a)
    assert c.patch('/platform/billing/', {'enforced': True}, format='json').status_code == 400
    r = c.patch('/platform/billing/', {'enforced': True, 'confirm': True}, format='json')
    assert r.status_code == 200 and r.json()['enforced'] is True and PricingConfig.get().billing_enforced is True
    from tenants import pricing_engine
    q = pricing_engine.quote(org_a)
    assert q['amount_payable'] == q['total'] > 0                           # the engine now charges
    assert AuditLog.objects.filter(model_name='tenants.PricingConfig').exists()
    off = c.patch('/platform/billing/', {'enforced': False}, format='json')                # switching off needs no confirmation
    assert off.status_code == 200 and off.json()['enforced'] is False
    assert c.patch('/platform/billing/', {}, format='json').status_code == 400


# ------------------------------------------------------------------ the monthly command


def test_the_monthly_command_invoices_only_paying_schools_once_and_only_when_billing_is_on(owner, org_a, org_b):
    paying_school(org_a)
    paying_school(org_b, status='trial')
    out = StringIO()
    call_command('generate_invoices', stdout=out)
    assert 'switched off' in out.getvalue() and Invoice.objects.count() == 0
    PricingConfig.objects.update_or_create(pk=1, defaults={'billing_enforced': True})
    call_command('generate_invoices', '--dry-run', stdout=out)
    assert 'Would make 1' in out.getvalue() and Invoice.objects.count() == 0
    call_command('generate_invoices', stdout=out)
    call_command('generate_invoices', stdout=out)                                          # again: no duplicate
    assert Invoice.objects.count() == 1 and Invoice.objects.get().subscription.organization == org_a
    assert UserProfile.objects.count() >= 0
