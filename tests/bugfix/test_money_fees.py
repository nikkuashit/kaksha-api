"""Fees: permissions, school isolation, own-children scoping, validation."""
import json
from datetime import date
from decimal import Decimal
from unittest import mock

import pytest

from fees.models import FeeType, FeeStructure, FeePayment, PaymentTransaction, StudentFee
from tests.bugfix.money_helpers import (
    link_parent, make_fee, make_grade, make_section, make_student, make_year,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def fee_a(org_a):
    return make_fee(org_a)


@pytest.fixture
def fee_b(org_b):
    return make_fee(org_b)


def parent_with_child(org, make_client, fee=None):
    client = make_client(org, 'parent')
    fee = fee or make_fee(org)
    link_parent(org, client.profile, fee.student)
    return client, fee


# ---- permissions -------------------------------------------------------------

def test_parent_cannot_collect_payment(org_a, make_client, fee_a):
    parent, fee = parent_with_child(org_a, make_client, fee_a)
    r = parent.post(f'/fees/student-fees/{fee.id}/collect_payment/', {'amount': '100'}, format='json')
    assert r.status_code == 403
    assert FeePayment.objects.count() == 0


def test_teacher_cannot_collect_or_generate(org_a, make_client, fee_a):
    teacher = make_client(org_a, 'school_staff', is_staff=True)
    assert teacher.post(f'/fees/student-fees/{fee_a.id}/collect_payment/', {'amount': '100'}, format='json').status_code == 403
    assert teacher.post('/fees/student-fees/generate_fees/', {'academic_year': str(fee_a.academic_year_id)}, format='json').status_code == 403
    assert teacher.post('/fees/structures/bulk_create/', {}, format='json').status_code == 403


def test_admin_collect_payment_and_no_overpay(org_a, make_client, fee_a):
    admin = make_client(org_a, 'school_admin')
    r = admin.post(f'/fees/student-fees/{fee_a.id}/collect_payment/', {'amount': '400'}, format='json')
    assert r.status_code == 201, r.content
    assert r.json()['updated_balance'] == '600.00'
    assert admin.post(f'/fees/student-fees/{fee_a.id}/collect_payment/', {'amount': '700'}, format='json').status_code == 400
    fee_a.refresh_from_db()
    assert fee_a.paid_amount == Decimal('400.00')
    p = FeePayment.objects.get()
    assert p.created_by_id == admin.profile.id


@pytest.mark.parametrize('url', [
    '/fees/fee-types/', '/fees/structures/', '/fees/discounts/',
])
def test_parent_cannot_write_config(org_a, make_client, url):
    parent = make_client(org_a, 'parent')
    assert parent.post(url, {'name': 'x', 'code': 'X'}, format='json').status_code == 403


def test_student_cannot_write_fee_type_or_edit_fee(org_a, make_client, fee_a):
    student = make_client(org_a, 'student')
    assert student.post('/fees/fee-types/', {'name': 'x', 'code': 'X'}, format='json').status_code == 403
    assert student.patch(f'/fees/student-fees/{fee_a.id}/', {'status': 'paid'}, format='json').status_code == 403


def test_parent_cannot_create_payment_or_mark_paid(org_a, make_client, fee_a):
    parent, fee = parent_with_child(org_a, make_client, fee_a)
    r = parent.post('/fees/payments/', {
        'student_fee': str(fee.id), 'amount': '10', 'payment_date': '2026-01-01', 'payment_method': 'cash',
    }, format='json')
    assert r.status_code == 403
    assert parent.patch(f'/fees/student-fees/{fee.id}/', {'paid_amount': '1000', 'status': 'paid'}, format='json').status_code == 403


def test_admin_cannot_set_paid_amount_or_status_on_student_fee(org_a, make_client, fee_a):
    admin = make_client(org_a, 'school_admin')
    r = admin.patch(f'/fees/student-fees/{fee_a.id}/', {'paid_amount': '1000', 'status': 'paid'}, format='json')
    assert r.status_code == 200
    fee_a.refresh_from_db()
    assert fee_a.paid_amount == 0 and fee_a.status == 'pending'


def test_direct_payment_create_validates_and_ignores_created_by(org_a, make_client, fee_a):
    admin = make_client(org_a, 'school_admin')
    other = make_client(org_a, 'school_admin')
    body = {'student_fee': str(fee_a.id), 'amount': '2000', 'payment_date': '2026-01-01',
            'payment_method': 'cash'}
    assert admin.post('/fees/payments/', body, format='json').status_code == 400  # overpay
    body['amount'] = '100'
    body['created_by'] = other.profile.id
    r = admin.post('/fees/payments/', body, format='json')
    assert r.status_code == 201, r.content
    assert FeePayment.objects.get().created_by_id == admin.profile.id
    body['amount'] = '-5'
    assert admin.post('/fees/payments/', body, format='json').status_code == 400


def test_reports_admin_only(org_a, make_client, fee_a):
    for role in ('parent', 'student', 'school_staff'):
        c = make_client(org_a, role)
        for ep in ('fee_summary', 'pending_fees', 'overdue_fees'):
            assert c.get(f'/fees/reports/{ep}/').status_code == 403, (role, ep)
    admin = make_client(org_a, 'school_admin')
    r = admin.get('/fees/reports/fee_summary/')
    assert r.status_code == 200
    assert Decimal(r.json()['total_fees']) == Decimal('1000.00')


# ---- own-children scoping ----------------------------------------------------

def test_parent_sees_only_own_children(org_a, make_client):
    parent, fee = parent_with_child(org_a, make_client)
    other_fee = make_fee(org_a)
    admin = make_client(org_a, 'school_admin')
    admin.post(f'/fees/student-fees/{fee.id}/collect_payment/', {'amount': '10'}, format='json')
    admin.post(f'/fees/student-fees/{other_fee.id}/collect_payment/', {'amount': '10'}, format='json')

    data = parent.get('/fees/student-fees/').json()
    rows = data['results'] if isinstance(data, dict) else data
    assert [x['id'] for x in rows] == [str(fee.id)]
    assert parent.get(f'/fees/student-fees/{other_fee.id}/').status_code == 404

    data = parent.get('/fees/payments/').json()
    rows = data['results'] if isinstance(data, dict) else data
    assert len(rows) == 1
    other_payment = FeePayment.objects.get(student_fee=other_fee)
    assert parent.get(f'/fees/payments/{other_payment.id}/').status_code == 404
    assert parent.get(f'/fees/payments/{other_payment.id}/generate_receipt/').status_code == 404
    own_payment = FeePayment.objects.get(student_fee=fee)
    assert parent.get(f'/fees/payments/{own_payment.id}/generate_receipt/').status_code == 200


def test_student_sees_only_own_fees(org_a, make_client):
    client = make_client(org_a, 'student')
    fee = make_fee(org_a, student=make_student(org_a, user_profile=client.profile))
    make_fee(org_a)
    data = client.get('/fees/student-fees/').json()
    rows = data['results'] if isinstance(data, dict) else data
    assert [x['id'] for x in rows] == [str(fee.id)]


# ---- school isolation --------------------------------------------------------

def test_cross_tenant_fee_visibility(org_a, org_b, make_client, fee_a, fee_b):
    admin = make_client(org_a, 'school_admin')
    for ep in ('fee-types', 'structures', 'student-fees', 'discounts'):
        data = admin.get(f'/fees/{ep}/').json()
        rows = data['results'] if isinstance(data, dict) else data
        ids = {x['id'] for x in rows}
        assert str(fee_b.id) not in ids
    rows = admin.get('/fees/student-fees/').json()
    rows = rows['results'] if isinstance(rows, dict) else rows
    assert [x['id'] for x in rows] == [str(fee_a.id)]
    assert admin.get(f'/fees/student-fees/{fee_b.id}/').status_code == 404
    assert admin.get(f'/fees/fee-types/{fee_b.fee_structure.fee_type_id}/').status_code == 404


def test_cross_tenant_collect_and_receipt(org_a, org_b, make_client, fee_b):
    admin_a = make_client(org_a, 'school_admin')
    assert admin_a.post(f'/fees/student-fees/{fee_b.id}/collect_payment/', {'amount': '5'}, format='json').status_code == 404
    pay = FeePayment.objects.create(student_fee=fee_b, amount=5, payment_date=date.today())
    assert admin_a.get(f'/fees/payments/{pay.id}/generate_receipt/').status_code == 404


def test_reports_scoped(org_a, org_b, make_client, fee_a, fee_b):
    admin = make_client(org_a, 'school_admin')
    assert Decimal(admin.get('/fees/reports/fee_summary/').json()['total_fees']) == Decimal('1000.00')
    pend = admin.get('/fees/reports/pending_fees/').json()
    assert pend['count'] == 1


def test_fee_type_code_unique_per_school(org_a, org_b, make_client):
    a = make_client(org_a, 'school_admin')
    b = make_client(org_b, 'school_admin')
    assert a.post('/fees/fee-types/', {'name': 'Tuition', 'code': 'tui'}, format='json').status_code == 201
    assert b.post('/fees/fee-types/', {'name': 'Tuition', 'code': 'TUI'}, format='json').status_code == 201
    assert a.post('/fees/fee-types/', {'name': 'Tuition 2', 'code': 'TUI'}, format='json').status_code == 400
    assert FeeType.all_objects.get(code='TUI', organization=org_a).organization == org_a


def test_fk_from_other_school_rejected(org_a, org_b, make_client, fee_b):
    admin = make_client(org_a, 'school_admin')
    year = make_year(org_a)
    r = admin.post('/fees/structures/', {
        'fee_type': str(fee_b.fee_structure.fee_type_id), 'academic_year': str(year.id),
        'grade': str(make_grade(year).id), 'amount': '5',
    }, format='json')
    assert r.status_code == 400
    r = admin.post('/fees/student-fees/', {
        'student': str(fee_b.student_id), 'fee_structure': str(fee_b.fee_structure_id),
        'academic_year': str(fee_b.academic_year_id), 'amount': '5', 'discount': '0',
        'final_amount': '5', 'due_date': '2026-12-01',
    }, format='json')
    assert r.status_code == 400
    r = admin.post('/fees/payments/', {
        'student_fee': str(fee_b.id), 'amount': '5', 'payment_date': '2026-01-01', 'payment_method': 'cash',
    }, format='json')
    assert r.status_code in (400, 404)
    assert FeePayment.objects.count() == 0


def test_bulk_create_validation(org_a, org_b, make_client, fee_a, fee_b):
    admin = make_client(org_a, 'school_admin')
    year = fee_a.academic_year
    g1 = make_grade(year)
    ft = fee_a.fee_structure.fee_type
    body = {'fee_type': str(ft.id), 'academic_year': str(year.id), 'grades': [str(g1.id)], 'amount': '100'}
    assert admin.post('/fees/structures/bulk_create/', body, format='json').status_code == 201
    import uuid
    assert admin.post('/fees/structures/bulk_create/', {**body, 'fee_type': str(uuid.uuid4())}, format='json').status_code == 404
    assert admin.post('/fees/structures/bulk_create/', {**body, 'academic_year': str(uuid.uuid4())}, format='json').status_code == 404
    assert admin.post('/fees/structures/bulk_create/', {**body, 'amount': '-1'}, format='json').status_code == 400
    # school B ids
    assert admin.post('/fees/structures/bulk_create/', {**body, 'fee_type': str(fee_b.fee_structure.fee_type_id)}, format='json').status_code == 404


def test_generate_fees_validation_and_scope(org_a, org_b, make_client, fee_a, fee_b):
    import uuid
    admin = make_client(org_a, 'school_admin')
    assert admin.post('/fees/student-fees/generate_fees/', {'academic_year': str(uuid.uuid4())}, format='json').status_code == 404
    assert admin.post('/fees/student-fees/generate_fees/', {'academic_year': str(fee_b.academic_year_id)}, format='json').status_code == 404
    # legacy due_day 31 must not crash
    fs = fee_a.fee_structure
    FeeStructure.objects.filter(pk=fs.pk).update(due_day=31)
    StudentFee.objects.all().delete()
    r = admin.post('/fees/student-fees/generate_fees/', {'academic_year': str(fee_a.academic_year_id)}, format='json')
    assert r.status_code == 201, r.content
    assert r.json()['created_count'] == 1
    assert StudentFee.objects.filter(student__organization=org_b).count() == 0


def test_receipt_without_fee_type(org_a, make_client, fee_a):
    admin = make_client(org_a, 'school_admin')
    FeeStructure.objects.filter(pk=fee_a.fee_structure_id).update(fee_type=None)
    pay = FeePayment.objects.create(student_fee=fee_a, amount=5, payment_date=date.today())
    r = admin.get(f'/fees/payments/{pay.id}/generate_receipt/')
    assert r.status_code == 200


# ---- model-level -------------------------------------------------------------

def test_late_fee_cap_zero(fee_a):
    s = fee_a.fee_structure
    s.late_fee_per_day = Decimal('5')
    s.max_late_fee = Decimal('0')
    assert s.calculate_late_fee(10) == Decimal('0.00')


def test_receipt_sequence_above_9999(fee_a):
    from django.utils import timezone
    prefix = f"RCP-{timezone.now().date().strftime('%Y%m%d')}"
    StudentFee.objects.filter(pk=fee_a.pk).update(final_amount=Decimal('10000'))
    fee_a.refresh_from_db()
    FeePayment.objects.create(student_fee=fee_a, amount=1, payment_date=date.today(), receipt_number=f'{prefix}-9999')
    nxt = FeePayment.generate_receipt_number()
    assert nxt == f'{prefix}-10000'
    FeePayment.objects.create(student_fee=fee_a, amount=1, payment_date=date.today(), receipt_number=nxt)
    assert FeePayment.generate_receipt_number() == f'{prefix}-10001'
