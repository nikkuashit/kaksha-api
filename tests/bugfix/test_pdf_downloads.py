"""PDF downloads: fee receipt + parent documents (report card, certificate, ID card)."""
from datetime import date
from decimal import Decimal

import pytest

from fees.models import FeePayment
from id_cards.models import IDCard
from reports.models import ReportCard, ReportCardTemplate
from student_certificates.models import CertificateTemplate
from tests.bugfix.money_helpers import link_parent, make_fee, make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db

DOCS = '/academics/parent-dashboard/documents/'


def pay(fee, amount='400.00'):
    return FeePayment.objects.create(
        student_fee=fee, amount=Decimal(amount), payment_date=date.today(),
        payment_method='cash', receipt_number=f'RCP-{FeePayment.objects.count() + 1}')


def is_pdf(r):
    return r.status_code == 200 and r['Content-Type'] == 'application/pdf' and r.content.startswith(b'%PDF')


@pytest.fixture
def world(org_a, make_client):
    fee = make_fee(org_a)
    child = fee.student
    parent = make_client(org_a, 'parent')
    link_parent(org_a, parent.profile, child)
    return fee, child, parent


def test_receipt_admin_and_linked_parent_ok(org_a, make_client, world):
    fee, child, parent = world
    p = pay(fee)
    url = f'/fees/payments/{p.id}/receipt_pdf/'
    admin = make_client(org_a, 'school_admin')
    r = admin.get(url)
    assert is_pdf(r)
    assert f'receipt_{p.receipt_number}.pdf' in r['Content-Disposition']
    assert 'attachment' in r['Content-Disposition']
    assert is_pdf(parent.get(url))


def test_receipt_other_parent_other_school_and_teacher_denied(org_a, org_b, make_client, world):
    fee, child, parent = world
    p = pay(fee)
    url = f'/fees/payments/{p.id}/receipt_pdf/'
    other_parent = make_client(org_a, 'parent')
    link_parent(org_a, other_parent.profile, make_student(org_a))
    assert other_parent.get(url).status_code in (403, 404)
    assert make_client(org_b, 'school_admin').get(url).status_code == 404
    assert make_client(org_a, 'school_staff').get(url).status_code in (403, 404)
    assert make_client(org_a, 'school_admin').get(f'/fees/payments/{p.id}/receipt_pdf/').status_code == 200


def test_documents_shape_and_id_card_null_when_none(org_a, make_client, world):
    fee, child, parent = world
    IDCard.all_objects.filter(student=child).delete()
    pay(fee)
    r = parent.get(f'{DOCS}{child.id}/')
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {'report_cards', 'certificates', 'id_card', 'receipts'}
    assert body['id_card'] is None and body['report_cards'] == [] and body['certificates'] == []
    rec = body['receipts'][0]
    assert set(rec) == {'payment_id', 'receipt_number', 'amount', 'payment_date', 'download_path'}
    assert is_pdf(parent.get(rec['download_path']))
    assert parent.get(f'{DOCS}{child.id}/id-card/pdf/').status_code == 404


def test_documents_id_card_present_and_downloadable(org_a, make_client, world):
    fee, child, parent = world
    if not IDCard.all_objects.filter(student=child).exists():
        pytest.skip('ID card not auto-issued')
    body = parent.get(f'{DOCS}{child.id}/').json()
    assert set(body['id_card']) == {'card_number', 'status', 'download_path'}
    assert is_pdf(parent.get(body['id_card']['download_path']))


def test_report_cards_only_published_and_downloadable(org_a, make_client, world):
    fee, child, parent = world
    year = fee.academic_year
    tpl = ReportCardTemplate.all_objects.create(organization=org_a, name='T', is_default=True, is_active=True)
    draft = ReportCard.objects.create(student=child, academic_year=year, term='T1', template=tpl)
    pub = ReportCard.objects.create(student=child, academic_year=year, term='T2', template=tpl, is_published=True)
    body = parent.get(f'{DOCS}{child.id}/').json()
    assert [x['id'] for x in body['report_cards']] == [str(pub.id)]
    assert set(body['report_cards'][0]) == {'id', 'term', 'academic_year', 'download_path'}
    assert is_pdf(parent.get(body['report_cards'][0]['download_path']))
    assert parent.get(f'{DOCS}{child.id}/report-card/{draft.id}/pdf/').status_code == 404


def test_report_card_of_other_child_is_404_and_not_listed(org_a, make_client, world):
    fee, child, parent = world
    other = make_student(org_a)
    tpl = ReportCardTemplate.all_objects.create(organization=org_a, name='T', is_default=True, is_active=True)
    rc = ReportCard.objects.create(student=other, academic_year=fee.academic_year, term='T1', template=tpl,
                                   is_published=True)
    assert parent.get(f'{DOCS}{child.id}/').json()['report_cards'] == []
    assert parent.get(f'{DOCS}{child.id}/report-card/{rc.id}/pdf/').status_code == 404
    assert parent.get(f'{DOCS}{other.id}/').status_code == 403
    assert parent.get(f'{DOCS}{other.id}/report-card/{rc.id}/pdf/').status_code == 403


def test_certificates_revoked_hidden(org_a, make_client, world):
    fee, child, parent = world
    admin = make_client(org_a, 'school_admin')
    tpl = CertificateTemplate.objects.create(
        organization=org_a, name='Bonafide', certificate_type='bonafide',
        body_template='{{student_name}}', number_prefix='BON-')
    ids = []
    for _ in range(2):
        r = admin.post('/certificates/certificates/issue/',
                       {'student_id': str(child.id), 'template_id': str(tpl.id)}, format='json')
        assert r.status_code == 201, r.content
        ids.append(r.json()['id'])
    from student_certificates.models import Certificate
    Certificate.objects.filter(id=ids[1]).update(is_valid=False)
    body = parent.get(f'{DOCS}{child.id}/').json()
    assert [c['id'] for c in body['certificates']] == [ids[0]]
    assert set(body['certificates'][0]) == {'id', 'title', 'issued_date', 'download_path'}
    assert is_pdf(parent.get(body['certificates'][0]['download_path']))
    assert parent.get(f'{DOCS}{child.id}/certificate/{ids[1]}/pdf/').status_code == 404


def test_documents_non_parent_and_other_school_denied(org_a, org_b, make_client, world):
    fee, child, parent = world
    assert make_client(org_a, 'school_admin').get(f'{DOCS}{child.id}/').status_code == 403
    assert make_client(org_b, 'parent').get(f'{DOCS}{child.id}/').status_code in (403, 404)
    assert parent.get(f'{DOCS}not-a-uuid/').status_code == 403
