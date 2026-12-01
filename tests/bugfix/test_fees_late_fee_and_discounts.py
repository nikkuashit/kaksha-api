"""Fees: late fee types, grace boundary, payability, discount rules, round-trip fields."""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from fees.models import FeeDiscount, FeePayment, FeeType, StudentFee
from tests.bugfix.money_helpers import link_parent, make_fee, make_year

pytestmark = pytest.mark.django_db

TODAY = date.today()


def overdue_fee(org, days=10, ltype='daily_fixed', value='10', grace=0, cap=None, amount='1000.00'):
    fee = make_fee(org, amount=amount)
    fs = fee.fee_structure
    fs.late_fee_type, fs.late_fee_per_day, fs.grace_days = ltype, Decimal(value), grace
    fs.max_late_fee = Decimal(cap) if cap is not None else None
    fs.save()
    fee.due_date = TODAY - timedelta(days=days)
    fee.save()
    return fee


# ---- each late fee type ---------------------------------------------------------

def test_late_fee_none(org_a):
    assert overdue_fee(org_a, ltype='none').late_fee_amount == Decimal('0.00')


def test_late_fee_daily_fixed(org_a):
    assert overdue_fee(org_a, days=10, value='10').late_fee_amount == Decimal('100.00')


def test_late_fee_one_time_fixed_is_flat(org_a):
    assert overdue_fee(org_a, days=1, ltype='one_time_fixed', value='75').late_fee_amount == Decimal('75.00')
    assert overdue_fee(org_a, days=90, ltype='one_time_fixed', value='75').late_fee_amount == Decimal('75.00')


def test_late_fee_percentage_per_month_started_blocks(org_a):
    # 2% of 1000 = 20 per started 30-day block
    assert overdue_fee(org_a, days=1, ltype='percentage_per_month', value='2').late_fee_amount == Decimal('20.00')
    assert overdue_fee(org_a, days=30, ltype='percentage_per_month', value='2').late_fee_amount == Decimal('20.00')
    assert overdue_fee(org_a, days=31, ltype='percentage_per_month', value='2').late_fee_amount == Decimal('40.00')


def test_late_fee_cap_applies_to_every_type(org_a):
    assert overdue_fee(org_a, days=10, value='10', cap='60').late_fee_amount == Decimal('60.00')
    assert overdue_fee(org_a, days=90, ltype='percentage_per_month', value='5', cap='80').late_fee_amount == Decimal('80.00')
    assert overdue_fee(org_a, days=5, ltype='one_time_fixed', value='500', cap='100').late_fee_amount == Decimal('100.00')


def test_grace_days_boundary(org_a):
    fee = overdue_fee(org_a, days=5, value='10', grace=5)
    assert fee.late_fee_amount == Decimal('0.00')                       # day 5: last free day
    assert fee.late_fee_as_of(TODAY + timedelta(days=1)) == Decimal('10.00')  # day 6: first late day
    assert overdue_fee(org_a, days=4, value='10', grace=5).late_fee_amount == Decimal('0.00')
    assert overdue_fee(org_a, days=6, value='10', grace=5).late_fee_amount == Decimal('10.00')


def test_not_overdue_no_late_fee(org_a):
    fee = overdue_fee(org_a, days=-3, value='10')
    assert fee.late_fee_amount == Decimal('0.00')


# ---- payability, serializer, receipts, reports ------------------------------------

def test_serializer_and_balance_include_late_fee(org_a, make_client):
    fee = overdue_fee(org_a, days=10, value='10')
    admin = make_client(org_a, 'school_admin')
    data = admin.get(f'/fees/student-fees/{fee.id}/').json()
    assert Decimal(data['late_fee_amount']) == Decimal('100.00')
    assert Decimal(data['total_payable']) == Decimal('1100.00')
    assert Decimal(data['balance']) == Decimal('1100.00')
    assert Decimal(data['base_balance']) == Decimal('1000.00')
    assert data['days_overdue'] == 10


def test_late_fee_is_payable_but_not_beyond(org_a, make_client):
    fee = overdue_fee(org_a, days=10, value='10')
    admin = make_client(org_a, 'school_admin')
    url = f'/fees/student-fees/{fee.id}/collect_payment/'
    assert admin.post(url, {'amount': '1100.01'}, format='json').status_code == 400
    r = admin.post(url, {'amount': '1000'}, format='json')
    assert r.status_code == 201
    assert r.json()['updated_balance'] == '100.00'
    fee.refresh_from_db()
    assert fee.status == 'partial'                     # base paid, late fee still owed
    assert admin.post(url, {'amount': '100'}, format='json').status_code == 201
    fee.refresh_from_db()
    assert fee.status == 'paid' and fee.late_fee_charged == Decimal('100.00')
    assert fee.amount_due == Decimal('0.00')
    assert admin.post(url, {'amount': '1'}, format='json').status_code == 400


def test_paid_fee_late_fee_is_frozen(org_a, make_client):
    fee = overdue_fee(org_a, days=10, value='10')
    admin = make_client(org_a, 'school_admin')
    admin.post(f'/fees/student-fees/{fee.id}/collect_payment/', {'amount': '1100'}, format='json')
    fee.refresh_from_db()
    fee.due_date = TODAY - timedelta(days=100)  # time passing must not change a settled fee
    assert fee.late_fee_amount == Decimal('100.00')


def test_receipt_shows_late_fee(org_a, make_client):
    fee = overdue_fee(org_a, days=10, value='10')
    admin = make_client(org_a, 'school_admin')
    admin.post(f'/fees/student-fees/{fee.id}/collect_payment/', {'amount': '500'}, format='json')
    pay = FeePayment.objects.get()
    r = admin.get(f'/fees/payments/{pay.id}/generate_receipt/').json()
    assert r['late_fee_amount'] == '100.00'
    assert r['balance_due'] == '600.00'


def test_fee_summary_includes_late_fees(org_a, make_client):
    overdue_fee(org_a, days=10, value='10')
    admin = make_client(org_a, 'school_admin')
    r = admin.get('/fees/reports/fee_summary/')
    assert r.status_code == 200, r.content
    d = r.json()
    assert Decimal(d['total_late_fees']) == Decimal('100.00')
    assert Decimal(d['total_fees']) == Decimal('1100.00')
    assert Decimal(d['total_pending']) == Decimal('1100.00')


def test_reports_defaulters_and_pending_use_real_late_fee(org_a, make_client):
    overdue_fee(org_a, days=10, value='10')
    admin = make_client(org_a, 'school_admin')
    for path in ('/reports/fee-reports/defaulters_list/', '/reports/fee-reports/pending_fees/'):
        r = admin.get(path)
        assert r.status_code == 200, (path, r.content)
        row = r.json()['results'][0]
        assert Decimal(str(row['late_fee_amount'])) == Decimal('100')
        assert Decimal(str(row['balance_due'])) == Decimal('1100')


# ---- structure fields round trip + validation --------------------------------------

def structure_payload(org, **extra):
    fee = make_fee(org)
    fs = fee.fee_structure
    return {
        'fee_type': str(fs.fee_type_id), 'academic_year': str(fs.academic_year_id),
        'grade': str(make_fee(org).fee_structure.grade_id), 'amount': '500.00', **extra,
    }, fs


def test_structure_new_fields_saved(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    payload, _ = structure_payload(
        org_a, frequency='half_yearly', grace_days=7, is_refundable=True,
        late_fee_type='percentage_per_month', late_fee_per_day='1.5', description='Lab fee',
    )
    r = admin.post('/fees/structures/', payload, format='json')
    assert r.status_code == 201, r.content
    d = admin.get(f"/fees/structures/{r.json()['id']}/").json()
    assert (d['frequency'], d['grace_days'], d['is_refundable'], d['late_fee_type'], d['description']) == \
        ('half_yearly', 7, True, 'percentage_per_month', 'Lab fee')


def test_structure_validation(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    payload, _ = structure_payload(org_a, late_fee_type='percentage_per_month', late_fee_per_day='150')
    assert admin.post('/fees/structures/', payload, format='json').status_code == 400
    payload, _ = structure_payload(org_a, late_fee_type='bogus')
    assert admin.post('/fees/structures/', payload, format='json').status_code == 400
    payload, _ = structure_payload(org_a, frequency='weekly')
    assert admin.post('/fees/structures/', payload, format='json').status_code == 400


def test_parent_cannot_mutate_structure_or_discount(org_a, make_client):
    parent = make_client(org_a, 'parent')
    fee = make_fee(org_a)
    assert parent.patch(f'/fees/structures/{fee.fee_structure_id}/', {'grace_days': 9}, format='json').status_code == 403
    assert parent.post('/fees/discounts/', {'name': 'x', 'value': '5'}, format='json').status_code == 403
    d = FeeDiscount.objects.create(organization=org_a, name='d', value=Decimal('5'))
    assert parent.patch(f'/fees/discounts/{d.id}/', {'max_amount': '1'}, format='json').status_code == 403
    assert parent.post(f'/fees/student-fees/{fee.id}/apply_discount/', {'discount': str(d.id)}, format='json').status_code == 403


def test_structure_tenant_isolation(org_a, org_b, make_client):
    fee_b = make_fee(org_b)
    admin_a = make_client(org_a, 'school_admin')
    assert admin_a.get(f'/fees/structures/{fee_b.fee_structure_id}/').status_code == 404
    assert admin_a.patch(f'/fees/structures/{fee_b.fee_structure_id}/', {'grace_days': 3}, format='json').status_code == 404


# ---- discounts ---------------------------------------------------------------------

def discount_payload(**extra):
    return {'name': 'Merit', 'discount_type': 'percentage', 'value': '10', 'criteria': 'merit', **extra}


def test_discount_new_fields_saved(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    year = make_year(org_a)
    r = admin.post('/fees/discounts/', discount_payload(
        code='merit10', academic_year=str(year.id), valid_from='2026-04-01', valid_to='2027-03-31',
        is_combinable=False, max_amount='250.00'), format='json')
    assert r.status_code == 201, r.content
    d = admin.get(f"/fees/discounts/{r.json()['id']}/").json()
    assert d['code'] == 'MERIT10' and d['academic_year'] == str(year.id)
    assert (d['valid_from'], d['valid_to'], d['is_combinable'], d['max_amount']) == \
        ('2026-04-01', '2027-03-31', False, '250.00')


def test_discount_validation(org_a, org_b, make_client):
    admin = make_client(org_a, 'school_admin')
    bad = admin.post('/fees/discounts/', discount_payload(valid_from='2026-05-01', valid_to='2026-04-01'), format='json')
    assert bad.status_code == 400 and 'valid_to' in bad.json()
    assert admin.post('/fees/discounts/', discount_payload(value='101'), format='json').status_code == 400
    assert admin.post('/fees/discounts/', discount_payload(code='dup'), format='json').status_code == 201
    assert admin.post('/fees/discounts/', discount_payload(code='DUP'), format='json').status_code == 400
    # same code in another school is fine; another school's year is rejected
    other = make_client(org_b, 'school_admin')
    assert other.post('/fees/discounts/', discount_payload(code='dup'), format='json').status_code == 201
    assert admin.post('/fees/discounts/', discount_payload(academic_year=str(make_year(org_b).id)), format='json').status_code == 400


def apply(client, fee, discount):
    return client.post(f'/fees/student-fees/{fee.id}/apply_discount/', {'discount': str(discount.id)}, format='json')


def test_apply_discount_with_max_amount_cap(org_a, make_client):
    fee = make_fee(org_a, amount='1000.00')
    d = FeeDiscount.objects.create(organization=org_a, name='d', value=Decimal('50'), max_amount=Decimal('200'))
    r = apply(make_client(org_a, 'school_admin'), fee, d)
    assert r.status_code == 200, r.content
    fee.refresh_from_db()
    assert fee.discount == Decimal('200.00') and fee.final_amount == Decimal('800.00')


def test_apply_discount_validity_enforced(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    fee = make_fee(org_a)
    expired = FeeDiscount.objects.create(organization=org_a, name='e', value=Decimal('5'), valid_to=TODAY - timedelta(days=1))
    future = FeeDiscount.objects.create(organization=org_a, name='f', value=Decimal('5'), valid_from=TODAY + timedelta(days=1))
    inactive = FeeDiscount.objects.create(organization=org_a, name='i', value=Decimal('5'), is_active=False)
    on_edge = FeeDiscount.objects.create(organization=org_a, name='ok', value=Decimal('5'), valid_to=TODAY)
    other_year = FeeDiscount.objects.create(organization=org_a, name='y', value=Decimal('5'), academic_year=make_year(org_a))
    for d in (expired, future, inactive, other_year):
        assert apply(admin, fee, d).status_code == 400, d.name
    assert apply(admin, fee, on_edge).status_code == 200


def test_non_combinable_cannot_stack(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    fee = make_fee(org_a)
    solo = FeeDiscount.objects.create(organization=org_a, name='solo', value=Decimal('5'), is_combinable=False)
    a = FeeDiscount.objects.create(organization=org_a, name='a', value=Decimal('5'))
    b = FeeDiscount.objects.create(organization=org_a, name='b', value=Decimal('5'))
    assert apply(admin, fee, a).status_code == 200
    assert apply(admin, fee, b).status_code == 200            # combinable stack fine
    assert apply(admin, fee, solo).status_code == 400          # non-combinable onto existing
    fee2 = make_fee(org_a)
    assert apply(admin, fee2, solo).status_code == 200
    assert apply(admin, fee2, a).status_code == 400            # existing non-combinable blocks
    fee.refresh_from_db()
    assert fee.discount == Decimal('100.00')                   # 5% + 5% of 1000
    assert apply(admin, fee, a).status_code == 400             # no double apply


def test_discount_locked_after_payment_and_removable(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    fee = make_fee(org_a)
    a = FeeDiscount.objects.create(organization=org_a, name='a', value=Decimal('10'))
    apply(admin, fee, a)
    r = admin.post(f'/fees/student-fees/{fee.id}/remove_discount/', {'discount': str(a.id)}, format='json')
    assert r.status_code == 200
    fee.refresh_from_db()
    assert fee.discount == 0 and fee.final_amount == Decimal('1000.00')
    admin.post(f'/fees/student-fees/{fee.id}/collect_payment/', {'amount': '10'}, format='json')
    assert apply(admin, fee, a).status_code == 400


def test_discount_tenant_isolation(org_a, org_b, make_client):
    admin_a = make_client(org_a, 'school_admin')
    d_b = FeeDiscount.objects.create(organization=org_b, name='b', value=Decimal('5'))
    fee_a = make_fee(org_a)
    assert apply(admin_a, fee_a, d_b).status_code == 404
    assert admin_a.get(f'/fees/discounts/{d_b.id}/').status_code == 404
    fee_b = make_fee(org_b)
    d_a = FeeDiscount.objects.create(organization=org_a, name='a', value=Decimal('5'))
    assert apply(admin_a, fee_b, d_a).status_code == 404


# ---- parent dashboard ----------------------------------------------------------------

def test_parent_dashboard_fees_include_late_fee(org_a, make_client):
    fee = overdue_fee(org_a, days=10, value='10')
    parent = make_client(org_a, 'parent')
    link_parent(org_a, parent.profile, fee.student)
    r = parent.get(f'/academics/parent-dashboard/fees/{fee.student_id}/')
    assert r.status_code == 200, r.content
    row = r.json()['fee_breakdown'][0]
    assert Decimal(str(row['late_fee_amount'])) == Decimal('100')
    assert Decimal(str(row['balance'])) == Decimal('1100')
    assert Decimal(str(row['amount_due'])) == Decimal('1000')
    assert Decimal(str(r.json()['summary']['total_pending'])) == Decimal('1100')
    # another parent (not linked) is still refused
    stranger = make_client(org_a, 'parent')
    link_parent(org_a, stranger.profile, make_fee(org_a).student)
    assert stranger.get(f'/academics/parent-dashboard/fees/{fee.student_id}/').status_code == 403
