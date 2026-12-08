"""Fee heads, per-head collection report, receipt template + PDF, data migration."""
from datetime import date
from decimal import Decimal

import pytest

from fees.heads import ensure_default_heads, head_for_fee_type
from fees.models import FeePayment, FeeType
from fees.models_heads import FeeHead, ReceiptTemplate
from tests.bugfix.money_helpers import link_parent, make_fee

pytestmark = pytest.mark.django_db


def pay(fee, amount='500.00'):
    return FeePayment.objects.create(student_fee=fee, amount=Decimal(amount), payment_date=date.today())


def test_structure_gets_head_from_fee_type(org_a):
    fee = make_fee(org_a)
    assert fee.fee_structure.fee_head.kind == 'tuition'
    assert fee.fee_structure.fee_head.organization_id == org_a.id


def test_custom_type_creates_custom_head(org_a):
    ft = FeeType.objects.create(organization=org_a, name='Robotics Club', code='ROBO')
    head = head_for_fee_type(ft)
    assert head.kind == 'custom' and head.code == 'ROBO'


def test_list_seeds_defaults_and_is_tenant_scoped(org_a, org_b, make_client):
    a, b = make_client(org_a), make_client(org_b)
    names = {h['name'] for h in a.get('/fees/fee-heads/').json().get('results', [])}
    assert {'Tuition', 'Transport', 'Exam', 'Uniform', 'Admission'} <= names
    head_a = FeeHead.all_objects.filter(organization=org_a).first()
    assert b.get(f'/fees/fee-heads/{head_a.id}/').status_code == 404
    assert not any(h['id'] == str(head_a.id) for h in b.get('/fees/fee-heads/').json().get('results', []))


def test_head_crud_roles_and_soft_delete(org_a, make_client):
    admin, parent = make_client(org_a), make_client(org_a, 'parent')
    r = admin.post('/fees/fee-heads/', {'name': 'Lab', 'code': 'lab', 'kind': 'custom', 'gst_percent': '18.00',
                                       'receipt_series': 'lb'}, format='json')
    assert r.status_code == 201, r.content
    assert r.json()['code'] == 'LAB' and r.json()['receipt_series'] == 'LB'
    dup = admin.post('/fees/fee-heads/', {'name': 'Lab2', 'code': 'LAB'}, format='json')
    assert dup.status_code == 400
    assert parent.post('/fees/fee-heads/', {'name': 'x', 'code': 'X'}, format='json').status_code == 403
    assert admin.delete(f"/fees/fee-heads/{r.json()['id']}/").status_code == 204
    assert FeeHead.all_objects.get(pk=r.json()['id']).is_active is False


def test_structure_api_backward_compatible_and_exposes_head(org_a, make_client):
    fee = make_fee(org_a)
    admin = make_client(org_a)
    data = admin.get(f'/fees/structures/{fee.fee_structure_id}/').json()
    assert data['fee_head_name'] == 'Tuition' and data['fee_type'] == str(fee.fee_structure.fee_type_id)
    other = FeeHead.all_objects.create(organization=org_a, name='Zed', code='ZED')
    r = admin.patch(f'/fees/structures/{fee.fee_structure_id}/', {'fee_head': str(other.id)}, format='json')
    assert r.status_code == 200 and r.json()['fee_head'] == str(other.id)


def test_cannot_assign_foreign_head(org_a, org_b, make_client):
    fee = make_fee(org_a)
    foreign = FeeHead.all_objects.create(organization=org_b, name='F', code='F')
    r = make_client(org_a).patch(f'/fees/structures/{fee.fee_structure_id}/', {'fee_head': str(foreign.id)}, format='json')
    assert r.status_code == 400


def test_collection_report_per_head_with_gst_and_csv(org_a, org_b, make_client):
    fee = make_fee(org_a, amount='1180.00')
    head = fee.fee_structure.fee_head
    head.gst_percent = Decimal('18.00')
    head.save()
    pay(fee, '1180.00')
    other_org_fee = make_fee(org_b, amount='999.00')
    pay(other_org_fee, '999.00')
    admin = make_client(org_a)
    body = admin.get('/fees/fee-heads/collection_report/').json()
    row = next(r for r in body['results'] if r['name'] == 'Tuition')
    assert Decimal(row['collected']) == Decimal('1180.00')
    assert Decimal(row['gst_collected']) == Decimal('180.00') and Decimal(row['net_collected']) == Decimal('1000.00')
    assert Decimal(body['totals']['collected']) == Decimal('1180.00')  # org_b not included
    csv_resp = admin.get('/fees/fee-heads/collection_report/?export=csv')
    assert csv_resp['Content-Type'].startswith('text/csv') and b'Tuition' in csv_resp.content
    assert make_client(org_a, 'parent').get('/fees/fee-heads/collection_report/').status_code == 403


def test_receipt_prefix_from_template_and_head_series(org_a, make_client):
    fee = make_fee(org_a)
    assert pay(fee, '10').receipt_number.startswith('RCP-')
    ReceiptTemplate.all_objects.create(organization=org_a, numbering_prefix='GVS')
    assert pay(fee, '10').receipt_number.startswith('GVS-')
    head = fee.fee_structure.fee_head
    head.receipt_series = 'TUI'
    head.save()
    fee.fee_structure.refresh_from_db()
    assert pay(fee, '10').receipt_number.startswith('TUI-')


def test_receipt_template_endpoint_isolation_and_validation(org_a, org_b, make_client):
    a, b = make_client(org_a), make_client(org_b)
    assert a.get('/fees/receipt-template/').json()['numbering_prefix'] == 'RCP'
    r = a.put('/fees/receipt-template/', {'header_text': 'Affil. No. 123', 'numbering_prefix': 'sv',
                                         'signatory_name': 'A. Principal', 'show_head_breakdown': True}, format='json')
    assert r.status_code == 200 and r.json()['numbering_prefix'] == 'SV'
    assert b.get('/fees/receipt-template/').json()['header_text'] == ''
    assert a.patch('/fees/receipt-template/', {'numbering_prefix': 'bad prefix!'}, format='json').status_code == 400
    assert make_client(org_a, 'parent').get('/fees/receipt-template/').status_code == 403
    assert make_client(org_a, 'school_staff').put('/fees/receipt-template/', {}, format='json').status_code == 403


def test_sample_and_unsaved_preview_pdf(org_a, make_client):
    a = make_client(org_a)
    r = a.get('/fees/receipt-template/preview/')
    assert r.status_code == 200 and r.content.startswith(b'%PDF')
    r = a.post('/fees/receipt-template/preview/', {'header_text': 'Line1\nLine2', 'terms': 'No refunds',
                                                  'signatory_name': 'X'}, format='json')
    assert r.status_code == 200 and r.content.startswith(b'%PDF')
    assert not ReceiptTemplate.all_objects.filter(organization=org_a).exists()  # preview never saves


def test_receipt_pdf_uses_template_and_breakdown(org_a, make_client):
    fee = make_fee(org_a, amount='1180.00')
    head = fee.fee_structure.fee_head
    head.gst_percent = Decimal('18.00')
    head.save()
    payment = pay(fee, '1180.00')
    ReceiptTemplate.all_objects.create(organization=org_a, header_text='CBSE 1234', show_head_breakdown=True,
                                       signatory_name='Principal', terms='Fees once paid are not refundable')
    from fees.pdf_generator import _receipt_context
    ctx = _receipt_context(payment)
    assert ctx['head_name'] == 'Tuition' and ctx['tax'] == Decimal('180.00')
    admin = make_client(org_a)
    r = admin.get(f'/fees/payments/{payment.id}/receipt_pdf/')
    assert r.status_code == 200 and r.content.startswith(b'%PDF')
    parent = make_client(org_a, 'parent')
    link_parent(org_a, parent.profile, fee.student)
    assert parent.get(f'/fees/payments/{payment.id}/receipt_pdf/').status_code == 200


def test_backfill_migration_logic(org_a):
    from importlib import import_module
    from django.apps import apps
    mig = import_module('fees.migrations.0008_backfill_fee_heads')
    fee = make_fee(org_a)
    fee.fee_structure.__class__.objects.filter(pk=fee.fee_structure_id).update(fee_head=None)
    FeeHead.all_objects.all().delete()
    mig.forwards(apps, None)
    fee.fee_structure.refresh_from_db()
    assert fee.fee_structure.fee_head.kind == 'tuition'
    assert FeeHead.all_objects.filter(organization=org_a).count() >= 5


def test_ensure_default_heads_idempotent(org_a):
    ensure_default_heads(org_a)
    n = FeeHead.all_objects.filter(organization=org_a).count()
    ensure_default_heads(org_a)
    assert FeeHead.all_objects.filter(organization=org_a).count() == n
