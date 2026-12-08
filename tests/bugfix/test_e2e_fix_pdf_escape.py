"""User text in PDFs must never break reportlab's Paragraph markup parser."""
from datetime import date
from decimal import Decimal

import pytest
from reportlab.platypus import Paragraph

from fees.models import FeePayment
from fees.models_heads import ReceiptTemplate
from kaksha.pdf_text import markup_paragraph, safe_para, safe_text
from reports.models import ReportCard, ReportCardTemplate
from reports.pdf_generator import ReportCardPDFGenerator
from tests.bugfix.money_helpers import make_fee

pytestmark = pytest.mark.django_db
EVIL = ['Thanks <b>unclosed', 'A & B <script>x</script>', '<i>bad</b>', 'x < y > z &amp; &bogus;']


def test_helpers():
    assert safe_text(None) == '' and safe_text('<b>&') == '&lt;b&gt;&amp;'
    assert safe_para('a\nb<') == 'a<br/>b&lt;'
    Paragraph(safe_para('<b>unclosed & <script>'), None or __import__('reportlab.lib.styles', fromlist=['x']).getSampleStyleSheet()['Normal'])
    markup_paragraph('<b>unclosed', __import__('reportlab.lib.styles', fromlist=['x']).getSampleStyleSheet()['Normal'])


@pytest.mark.parametrize('evil', EVIL)
def test_receipt_template_text_and_remarks(org_a, make_client, evil):
    admin = make_client(org_a, 'school_admin')
    fee = make_fee(org_a)
    pay = FeePayment.objects.create(student_fee=fee, amount=Decimal('10'), payment_date=date.today(), remarks=evil)
    ReceiptTemplate.all_objects.create(organization=org_a, header_text=evil, footer_text=evil, terms=evil,
                                       signatory_name=evil, signatory_title=evil)
    r = admin.get(f'/fees/payments/{pay.id}/receipt_pdf/')
    assert r.status_code == 200 and r.content.startswith(b'%PDF')
    r = admin.get('/fees/receipt-template/preview/')
    assert r.status_code == 200 and r.content.startswith(b'%PDF')
    r = admin.post('/fees/receipt-template/preview/', {'header_text': evil, 'footer_text': evil, 'terms': evil},
                   format='json')
    assert r.status_code == 200 and r.content.startswith(b'%PDF')


@pytest.mark.parametrize('board', ['generic', 'cbse'])
def test_report_card_remarks_and_names(org_a, board):
    from tests.bugfix.acad_helpers import make_grade, make_section, make_student, make_year
    year = make_year(org_a)
    section = make_section(org_a, make_grade(org_a, year))
    student = make_student(org_a, section)
    student.first_name = 'Ann <b>'
    student.save()
    tpl = ReportCardTemplate.all_objects.create(organization=org_a, name='T', is_default=True, is_active=True)
    rc = ReportCard.objects.create(student=student, academic_year=year, section=section, term='T <1> &',
                                   template=tpl, class_teacher_remarks='<b>unclosed', principal_remarks='a & <i>')
    pdf = ReportCardPDFGenerator(rc, tpl, board, 'en').generate()
    assert bytes(pdf.read()).startswith(b'%PDF')


def test_certificate_template_text_and_signatures(org_a, make_client):
    from student_certificates.models import CertificateTemplate
    from student_certificates.models import create_certificate
    from student_certificates.pdf_generator import generate_certificate_pdf
    from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year
    section = make_section(make_grade(make_year(org_a)))
    kid = make_student(org_a, section)
    kid.first_name = 'Ann <b> &'
    kid.save()
    tpl = CertificateTemplate.objects.create(
        organization=org_a, name='b', certificate_type='bonafide', number_prefix='B-',
        body_template='{{student_name}} <b>unclosed', header_text='<i>x', footer_text='a & b <',
        signature_lines=[{'name': 'P <b>', 'title': 'Head & Co'}])
    admin = make_client(org_a, 'school_admin')
    r = admin.post('/certificates/certificates/issue/', {'student_id': str(kid.id), 'template_id': str(tpl.id)},
                   format='json')
    assert r.status_code == 201, r.content
    r = admin.get(f"/certificates/certificates/{r.json()['id']}/download/")
    assert r.status_code == 200 and r.content.startswith(b'%PDF')


def test_export_pdf_titles(org_a):
    from reports.exports import _render_pdf
    out = _render_pdf('Fees <b> & more', [{'na<me>': 'x <b', 'v': '&'}])
    assert bytes(out).startswith(b'%PDF')
