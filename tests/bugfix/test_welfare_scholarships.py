"""Admission category / RTE tags, scholarships applied to invoices, report, isolation."""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from fees.models import FeeDiscount, FeePayment, FeeStructure, FeeType, StudentFee
from tests.bugfix.money_helpers import make_fee, make_grade, make_section, make_student, make_year
from welfare.models import FeeScholarshipLine, Scholarship, StudentCategory, StudentScholarship

pytestmark = pytest.mark.django_db


def award(admin, student, scholarship, **kw):
    return admin.post('/welfare/awards/', {'student': str(student.id), 'scholarship': str(scholarship.id), **kw},
                      format='json')


def sch(org, **kw):
    d = dict(organization=org, name='Merit', scholarship_type='percentage', value=Decimal('10'))
    d.update(kw)
    return Scholarship.all_objects.create(**d)


# ------------------------------ categories ---------------------------------

def test_category_upsert_rte_flag_and_reference(org_a, make_client):
    fee = make_fee(org_a)
    staff = make_client(org_a, 'school_admin')  # categories are office-only writes
    r = staff.post('/welfare/student-categories/', {'student': str(fee.student_id), 'category': 'rte',
                                                   'rte_reference_no': 'RTE/2026/77'}, format='json')
    assert r.status_code == 201 and r.json()['is_rte'] is True
    r = staff.post('/welfare/student-categories/', {'student': str(fee.student_id), 'category': 'sibling',
                                                   'is_rte': False}, format='json')
    assert r.status_code == 200 and r.json()['category'] == 'sibling' and r.json()['is_rte'] is False
    assert StudentCategory.all_objects.filter(student=fee.student).count() == 1
    assert staff.get(f'/welfare/student-categories/?student={fee.student_id}').json()['results'][0]['category'] == 'sibling'


def test_category_requires_rte_reference_when_rte_and_roles(org_a, make_client):
    fee = make_fee(org_a)
    staff = make_client(org_a, 'school_admin')  # categories are office-only writes
    r = staff.post('/welfare/student-categories/', {'student': str(fee.student_id), 'category': 'rte',
                                                   'rte_reference_no': ' '}, format='json')
    assert r.status_code == 400
    assert make_client(org_a, 'parent').get('/welfare/student-categories/').status_code == 403


def test_category_cross_tenant(org_a, org_b, make_client):
    fee_b = make_fee(org_b)
    assert make_client(org_a).post('/welfare/student-categories/', {'student': str(fee_b.student_id)},
                                   format='json').status_code == 400
    StudentCategory.all_objects.create(organization=org_b, student=fee_b.student, category='rte')
    assert make_client(org_a).get('/welfare/student-categories/').json()['results'] == []


# ------------------------------ scholarships -------------------------------

def test_percentage_award_reduces_unpaid_invoice_as_discount_line(org_a, make_client):
    fee = make_fee(org_a, amount='1000.00')
    s = sch(org_a, value=Decimal('25'))
    admin = make_client(org_a)
    r = award(admin, fee.student, s)
    assert r.status_code == 201, r.content
    assert r.json()['invoice_summary']['applied_invoices'] == 1
    fee.refresh_from_db()
    assert fee.discount == Decimal('250.00') and fee.final_amount == Decimal('750.00') and fee.balance == Decimal('750.00')
    assert FeeScholarshipLine.objects.get(student_fee=fee).amount == Decimal('250.00')
    assert fee.amount == Decimal('1000.00')  # original amount untouched


def test_paid_or_partly_paid_invoice_is_never_changed(org_a, make_client):
    fee = make_fee(org_a, amount='1000.00')
    FeePayment.objects.create(student_fee=fee, amount=Decimal('100'), payment_date=date.today())
    s = sch(org_a, value=Decimal('50'))
    r = award(make_client(org_a), fee.student, s)
    assert r.json()['invoice_summary'] == {'applied_invoices': 0, 'skipped_paid_invoices': 1, 'discount_total': '0.00'}
    fee.refresh_from_db()
    assert fee.discount == 0 and fee.final_amount == Decimal('1000.00')


def test_revoke_removes_from_unpaid_but_keeps_on_paid(org_a, make_client):
    fee = make_fee(org_a, amount='1000.00')
    s = sch(org_a, value=Decimal('10'))
    admin = make_client(org_a)
    a = award(admin, fee.student, s).json()
    # a second invoice for the same student gets paid after the award was applied
    fs2 = FeeStructure.objects.create(fee_type=FeeType.objects.create(organization=org_a, name='Exam', code='EX1'),
                                      academic_year=fee.academic_year, grade=fee.fee_structure.grade, amount=Decimal('500'))
    fee2 = StudentFee.objects.create(student=fee.student, fee_structure=fs2, academic_year=fee.academic_year,
                                     amount=Decimal('500'), final_amount=Decimal('500'), due_date=date.today() + timedelta(days=5))
    admin.post(f"/welfare/awards/{a['id']}/apply/")
    fee2.refresh_from_db()
    assert fee2.discount == Decimal('50.00')
    FeePayment.objects.create(student_fee=fee2, amount=Decimal('50'), payment_date=date.today())
    r = admin.post(f"/welfare/awards/{a['id']}/revoke/")
    assert r.json()['invoice_summary'] == {'removed_lines': 1, 'kept_on_paid_invoices': 1}
    fee.refresh_from_db(); fee2.refresh_from_db()
    assert fee.discount == 0 and fee.final_amount == Decimal('1000.00')
    assert fee2.discount == Decimal('50.00')


def test_fixed_total_spread_over_invoices_and_capped(org_a, make_client):
    fee = make_fee(org_a, amount='300.00')
    ft = FeeType.objects.create(organization=org_a, name='Tuition 2', code='T2X')
    fs2 = FeeStructure.objects.create(fee_type=ft, academic_year=fee.academic_year,
                                      grade=fee.fee_structure.grade, amount=Decimal('300'))
    fee2 = StudentFee.objects.create(student=fee.student, fee_structure=fs2, academic_year=fee.academic_year,
                                     amount=Decimal('300'), final_amount=Decimal('300'),
                                     due_date=date.today() + timedelta(days=40))
    s = sch(org_a, scholarship_type='fixed', value=Decimal('400'))
    award(make_client(org_a), fee.student, s)
    fee.refresh_from_db(); fee2.refresh_from_db()
    assert fee.discount == Decimal('300.00') and fee2.discount == Decimal('100.00')


def test_applicable_heads_and_validity_window(org_a, make_client):
    fee = make_fee(org_a, amount='1000.00')
    from fees.models_heads import FeeHead
    other = FeeHead.all_objects.create(organization=org_a, name='Transport', code='TRX')
    s = sch(org_a)
    s.applicable_fee_heads.add(other)
    award(make_client(org_a), fee.student, s)
    fee.refresh_from_db()
    assert fee.discount == 0  # tuition head not covered
    s2 = sch(org_a, name='Old', valid_to=date.today() - timedelta(days=30))
    award(make_client(org_a), fee.student, s2)
    fee.refresh_from_db()
    assert fee.discount == 0  # window ended before due date


def test_scholarship_stacks_with_fee_discount_rule_and_survives_recalc(org_a, make_client):
    fee = make_fee(org_a, amount='1000.00')
    rule = FeeDiscount.objects.create(organization=org_a, name='Sib', discount_type='fixed', value=Decimal('100'))
    fee.apply_discount(rule)
    award(make_client(org_a), fee.student, sch(org_a, value=Decimal('10')))
    fee.refresh_from_db()
    assert fee.discount == Decimal('190.00')  # 100 rule + 10% of the remaining 900
    fee.recalculate_discount()
    fee.refresh_from_db()
    assert fee.discount == Decimal('190.00')


def test_new_invoices_get_active_awards(org_a, make_client):
    fee = make_fee(org_a, amount='1000.00')
    award(make_client(org_a), fee.student, sch(org_a, value=Decimal('20')))
    student = fee.student
    fee.delete()
    admin = make_client(org_a)
    r = admin.post('/fees/student-fees/generate_fees/', {'academic_year': str(fee.academic_year_id),
                                                         'students': [str(student.id)]}, format='json')
    assert r.status_code == 201 and r.json()['created_count'] == 1
    assert Decimal(r.json()['fees'][0]['discount']) == Decimal('200.00')


def test_duplicate_award_and_validation(org_a, make_client):
    fee = make_fee(org_a)
    s = sch(org_a)
    admin = make_client(org_a)
    assert award(admin, fee.student, s).status_code == 201
    assert award(admin, fee.student, s).status_code == 400
    r = admin.post('/welfare/scholarships/', {'name': 'X', 'scholarship_type': 'percentage', 'value': '150'}, format='json')
    assert r.status_code == 400
    r = admin.post('/welfare/scholarships/', {'name': 'Y', 'scholarship_type': 'fixed', 'value': '500',
                                              'valid_from': '2026-05-01', 'valid_to': '2026-04-01'}, format='json')
    assert r.status_code == 400


def test_scholarship_tenant_and_role_isolation(org_a, org_b, make_client):
    fee_a, fee_b = make_fee(org_a), make_fee(org_b)
    sb = sch(org_b)
    admin_a = make_client(org_a)
    assert admin_a.get(f'/welfare/scholarships/{sb.id}/').status_code == 404
    assert award(admin_a, fee_a.student, sb).status_code == 400  # foreign scholarship
    assert award(admin_a, fee_b.student, sch(org_a)).status_code == 400  # foreign student
    ab = StudentScholarship.all_objects.create(organization=org_b, student=fee_b.student, scholarship=sb)
    assert admin_a.post(f'/welfare/awards/{ab.id}/revoke/').status_code == 404
    assert make_client(org_a, 'parent').get('/welfare/scholarships/').status_code == 403
    assert make_client(org_a, 'school_staff').post('/welfare/scholarships/', {}, format='json').status_code == 403


def test_scholarship_delete_is_soft(org_a, make_client):
    s = sch(org_a)
    assert make_client(org_a).delete(f'/welfare/scholarships/{s.id}/').status_code == 204
    s.refresh_from_db()
    assert s.is_active is False


# --------------------------------- report ----------------------------------

def test_report_counts_and_amounts_per_class_and_csv(org_a, org_b, make_client):
    year = make_year(org_a)
    g5, g6 = make_grade(year, 5), make_grade(year, 6)
    sec5 = make_section(g5)
    s5a, s5b, s6 = make_student(org_a, sec5), make_student(org_a, sec5), make_student(org_a, make_section(g6))
    StudentCategory.all_objects.create(organization=org_a, student=s5a, category='rte', rte_reference_no='R1')
    StudentCategory.all_objects.create(organization=org_a, student=s6, category='sports_quota')
    fs = FeeStructure.objects.create(fee_type=FeeType.objects.create(organization=org_a, name='Tuition', code='TT'),
                                     academic_year=year, grade=g5, amount=Decimal('1000'))
    StudentFee.objects.create(student=s5b, fee_structure=fs, academic_year=year, amount=Decimal('1000'),
                              final_amount=Decimal('1000'), due_date=date.today() + timedelta(days=3))
    admin = make_client(org_a)
    award(admin, s5b, sch(org_a, value=Decimal('10')))
    make_fee(org_b)  # another school never leaks in
    body = admin.get('/welfare/reports/summary/').json()
    row5 = next(r for r in body['results'] if r['grade'] == g5.name)
    assert row5['students'] == 2 and row5['rte_students'] == 1 and row5['scholarship_students'] == 1
    assert Decimal(row5['scholarship_amount']) == Decimal('100.00')
    row6 = next(r for r in body['results'] if r['grade'] == g6.name)
    assert row6['quota_students'] == 1 and row6['rte_students'] == 0
    assert body['totals']['students'] == 3 and body['category_counts']['rte'] == 1
    csv = admin.get('/welfare/reports/summary/?export=csv')
    assert csv['Content-Type'].startswith('text/csv') and b'Total' in csv.content
    assert make_client(org_a, 'school_staff').get('/welfare/reports/summary/').status_code == 403
