"""Regression tests: welfare awards/categories (H4, 3.2, 3.3, H5 welfare part)."""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from fees.models import FeePayment, FeeStructure, FeeType, StudentFee
from tests.bugfix.money_helpers import make_fee, make_grade, make_section, make_student, make_year
from welfare.models import FeeScholarshipLine, Scholarship, StudentCategory, StudentScholarship

pytestmark = pytest.mark.django_db


def sch(org, **kw):
    d = dict(organization=org, name='Merit', scholarship_type='percentage', value=Decimal('10'))
    d.update(kw)
    return Scholarship.all_objects.create(**d)


def award(admin, student, scholarship, **kw):
    return admin.post('/welfare/awards/', {'student': str(student.id), 'scholarship': str(scholarship.id), **kw},
                      format='json')


def second_fee(fee, amount='1000', days=40):
    fs = FeeStructure.objects.create(fee_type=FeeType.objects.create(organization=fee.student.organization, name='X',
                                                                     code=f'X{days}'),
                                     academic_year=fee.academic_year, grade=fee.fee_structure.grade,
                                     amount=Decimal(amount))
    return StudentFee.objects.create(student=fee.student, fee_structure=fs, academic_year=fee.academic_year,
                                     amount=Decimal(amount), final_amount=Decimal(amount),
                                     due_date=date.today() + timedelta(days=days))


# ------------------------------- H4: validation on update --------------------
def test_h4_patch_percent_over_100_rejected(org_a, make_client):
    fee = make_fee(org_a)
    admin = make_client(org_a)
    a = award(admin, fee.student, sch(org_a)).json()
    r = admin.patch(f"/welfare/awards/{a['id']}/", {'value': '500'}, format='json')
    assert r.status_code == 400
    assert StudentScholarship.all_objects.get(pk=a['id']).value is None
    # percentage scholarship: PUT-style change of the scholarship keeps the check, fixed may exceed 100
    fixed = sch(org_a, name='Fix', scholarship_type='fixed', value=Decimal('50'))
    b = award(admin, fee.student, fixed).json()
    assert admin.patch(f"/welfare/awards/{b['id']}/", {'value': '500'}, format='json').status_code == 200


def test_h4_reactivating_revoked_duplicate_is_400_not_500(org_a, make_client):
    fee = make_fee(org_a)
    admin = make_client(org_a)
    s = sch(org_a)
    first = award(admin, fee.student, s).json()
    admin.post(f"/welfare/awards/{first['id']}/revoke/")
    second = award(admin, fee.student, s).json()
    r = admin.patch(f"/welfare/awards/{first['id']}/", {'status': 'active'}, format='json')
    assert r.status_code == 400, r.content
    assert StudentScholarship.all_objects.get(pk=first['id']).status == 'revoked'
    assert StudentScholarship.all_objects.get(pk=second['id']).status == 'active'


def test_h4_duplicate_create_race_maps_to_400(org_a, make_client, monkeypatch):
    """The unique constraint firing after validation passed (a concurrent award) is a 400."""
    fee = make_fee(org_a)
    admin = make_client(org_a)
    s = sch(org_a)
    assert award(admin, fee.student, s).status_code == 201
    from welfare.serializers import StudentScholarshipSerializer
    monkeypatch.setattr(StudentScholarshipSerializer, 'validate', lambda self, attrs: attrs)
    r = award(admin, fee.student, s)
    assert r.status_code == 400, r.content


def test_h4_soft_deleted_student_and_inactive_scholarship_rejected(org_a, make_client):
    fee = make_fee(org_a)
    admin = make_client(org_a)
    inactive = sch(org_a, name='Old', is_active=False)
    assert award(admin, fee.student, inactive).status_code == 400
    other = make_fee(org_a)
    other.student.soft_delete()
    assert award(admin, other.student, sch(org_a, name='New')).status_code == 400
    assert StudentScholarship.all_objects.count() == 0


def test_h4_revoke_inactive_scholarship_award_still_possible(org_a, make_client):
    fee = make_fee(org_a)
    admin = make_client(org_a)
    s = sch(org_a)
    a = award(admin, fee.student, s).json()
    s.is_active = False
    s.save()
    assert admin.patch(f"/welfare/awards/{a['id']}/", {'remarks': 'note'}, format='json').status_code == 200
    assert admin.patch(f"/welfare/awards/{a['id']}/", {'status': 'revoked'}, format='json').status_code == 200


def test_h4_changing_student_cleans_old_lines(org_a, make_client):
    fee = make_fee(org_a, amount='1000.00')
    other = make_fee(org_a, amount='1000.00')
    admin = make_client(org_a)
    a = award(admin, fee.student, sch(org_a, value=Decimal('10'))).json()
    fee.refresh_from_db()
    assert fee.discount == Decimal('100.00')
    r = admin.patch(f"/welfare/awards/{a['id']}/", {'student': str(other.student_id)}, format='json')
    assert r.status_code == 200, r.content
    fee.refresh_from_db()
    other.refresh_from_db()
    assert fee.discount == 0 and fee.final_amount == Decimal('1000.00')
    assert not FeeScholarshipLine.objects.filter(student_fee=fee).exists()
    assert other.discount == Decimal('100.00')
    assert FeeScholarshipLine.objects.filter(award_id=a['id']).count() == 1


def test_h4_changing_student_blocked_when_paid_invoice_holds_a_line(org_a, make_client):
    fee = make_fee(org_a, amount='1000.00')
    other = make_fee(org_a)
    admin = make_client(org_a)
    a = award(admin, fee.student, sch(org_a, value=Decimal('10'))).json()
    FeePayment.objects.create(student_fee=fee, amount=Decimal('50'), payment_date=date.today())
    r = admin.patch(f"/welfare/awards/{a['id']}/", {'student': str(other.student_id)}, format='json')
    assert r.status_code == 400
    assert StudentScholarship.all_objects.get(pk=a['id']).student_id == fee.student_id


# ------------------------------- 3.2: fixed recompute ------------------------
def test_3_2_fixed_award_edit_recomputed_from_scratch(org_a, make_client):
    fee1 = make_fee(org_a, amount='1000.00')
    fee2 = second_fee(fee1)
    admin = make_client(org_a)
    a = award(admin, fee1.student, sch(org_a, scholarship_type='fixed', value=Decimal('1500'))).json()
    fee1.refresh_from_db(); fee2.refresh_from_db()
    assert (fee1.discount, fee2.discount) == (Decimal('1000.00'), Decimal('500.00'))
    assert admin.patch(f"/welfare/awards/{a['id']}/", {'value': '700'}, format='json').status_code == 200
    fee1.refresh_from_db(); fee2.refresh_from_db()
    assert (fee1.discount, fee2.discount) == (Decimal('700.00'), Decimal('0.00'))
    assert FeeScholarshipLine.objects.filter(award_id=a['id']).count() == 1
    assert admin.patch(f"/welfare/awards/{a['id']}/", {'value': '1200'}, format='json').status_code == 200
    fee1.refresh_from_db(); fee2.refresh_from_db()
    assert (fee1.discount, fee2.discount) == (Decimal('1000.00'), Decimal('200.00'))
    assert fee1.final_amount == Decimal('0.00') and fee2.balance == Decimal('800.00')


def test_3_2_fixed_recompute_respects_paid_invoice_line(org_a, make_client):
    fee1 = make_fee(org_a, amount='1000.00')
    fee2 = second_fee(fee1)
    admin = make_client(org_a)
    a = award(admin, fee1.student, sch(org_a, scholarship_type='fixed', value=Decimal('300'))).json()
    FeePayment.objects.create(student_fee=fee1, amount=Decimal('100'), payment_date=date.today())
    assert admin.patch(f"/welfare/awards/{a['id']}/", {'value': '500'}, format='json').status_code == 200
    fee1.refresh_from_db(); fee2.refresh_from_db()
    assert fee1.discount == Decimal('300.00')  # paid invoice untouched
    assert fee2.discount == Decimal('200.00')  # only the rest of the new total
    total = sum(l.amount for l in FeeScholarshipLine.objects.filter(award_id=a['id']))
    assert total == Decimal('500.00')


# ------------------------------- 3.3 ----------------------------------------
def test_3_3a_rte_requires_reference_even_when_omitted(org_a, make_client):
    fee = make_fee(org_a)
    admin = make_client(org_a)
    r = admin.post('/welfare/student-categories/', {'student': str(fee.student_id), 'category': 'rte'}, format='json')
    assert r.status_code == 400 and 'rte_reference_no' in r.json()
    assert not StudentCategory.all_objects.exists()
    # an existing reference satisfies a later partial change
    assert admin.post('/welfare/student-categories/', {'student': str(fee.student_id), 'category': 'rte',
                                                       'rte_reference_no': 'R/1'}, format='json').status_code == 201
    row = StudentCategory.all_objects.get()
    assert admin.patch(f'/welfare/student-categories/{row.id}/', {'remarks': 'x'}, format='json').status_code == 200
    assert admin.patch(f'/welfare/student-categories/{row.id}/', {'rte_reference_no': ''},
                       format='json').status_code == 400
    # switching a general row to rte without a reference
    other = make_fee(org_a)
    g = StudentCategory.all_objects.create(organization=org_a, student=other.student, category='general')
    assert admin.patch(f'/welfare/student-categories/{g.id}/', {'category': 'rte'}, format='json').status_code == 400


def test_3_3b_patch_student_to_one_with_category_is_400(org_a, make_client):
    f1, f2 = make_fee(org_a), make_fee(org_a)
    admin = make_client(org_a)
    c1 = StudentCategory.all_objects.create(organization=org_a, student=f1.student, category='general')
    StudentCategory.all_objects.create(organization=org_a, student=f2.student, category='sibling')
    r = admin.patch(f'/welfare/student-categories/{c1.id}/', {'student': str(f2.student_id)}, format='json')
    assert r.status_code == 400, r.content
    c1.refresh_from_db()
    assert c1.student_id == f1.student_id
    f3 = make_fee(org_a)
    assert admin.patch(f'/welfare/student-categories/{c1.id}/', {'student': str(f3.student_id)},
                       format='json').status_code == 200


def test_3_3c_revoke_null_remarks(org_a, make_client):
    fee = make_fee(org_a)
    admin = make_client(org_a)
    a = award(admin, fee.student, sch(org_a), remarks='first').json()
    r = admin.post(f"/welfare/awards/{a['id']}/revoke/", {'remarks': None}, format='json')
    assert r.status_code == 200, r.content
    obj = StudentScholarship.all_objects.get(pk=a['id'])
    assert obj.status == 'revoked' and obj.remarks == 'first'
    b = award(admin, fee.student, sch(org_a, name='B'), remarks='keep').json()
    admin.post(f"/welfare/awards/{b['id']}/revoke/", {'remarks': 'because'}, format='json')
    assert StudentScholarship.all_objects.get(pk=b['id']).remarks == 'because'


# ------------------------------- H5 welfare part ----------------------------
def test_h5_report_csv_escapes_grade_and_requires_same_tenant(org_a, org_b, make_client):
    year = make_year(org_a)
    grade = make_grade(year, 5)
    grade.name = '=HYPERLINK("http://evil","x")'
    grade.save()
    make_student(org_a, make_section(grade))
    admin = make_client(org_a)
    r = admin.get('/welfare/reports/summary/?export=csv')
    body = r.content.decode()
    assert "'=HYPERLINK" in body
    assert '\n=HYPERLINK' not in body

    # logged into school A but asking for school B's data: denied, no rows
    cross = make_client(org_a, 'school_admin', header_org=org_b)
    assert cross.get('/welfare/reports/summary/').status_code == 403


def test_h5_report_viewset_has_tenant_permission():
    from tenants.permissions import IsSameTenant
    from welfare.views import WelfareReportViewSet
    assert IsSameTenant in WelfareReportViewSet.permission_classes
