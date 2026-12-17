"""Receipts carry a signed code and a QR; the public page confirms only genuine ones."""
from datetime import date
from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from fees import verification as v
from fees.models import FeePayment
from fees.pdf_generator import generate_receipt_pdf, generate_sample_receipt_pdf
from tests.bugfix.money_helpers import make_fee
from tests.identity.pdfutil import content

pytestmark = pytest.mark.django_db


@pytest.fixture
def payment(org_a):
    fee = make_fee(org_a)
    return FeePayment.objects.create(student_fee=fee, amount=Decimal('10.00'), payment_date=date(2026, 12, 16))


def url(number, code):
    return f'/fees/receipts/verify/{number}/{code}/'


def test_the_code_is_stable_unguessable_and_tied_to_the_number():
    a, b = v.receipt_code('RCP-20261216-0001'), v.receipt_code('RCP-20261216-0002')
    assert a == v.receipt_code('RCP-20261216-0001') and a != b
    assert len(a) == 12 and a == a.upper() and a.isalnum()
    assert v.code_matches('RCP-20261216-0001', a.lower()) and not v.code_matches('RCP-20261216-0001', b)
    assert not v.code_matches('RCP-20261216-0001', '') and not v.code_matches('RCP-20261216-0001', None)


def test_the_code_depends_on_the_server_secret(settings):
    before = v.receipt_code('RCP-1')
    settings.SECRET_KEY = 'a-different-secret'
    assert v.receipt_code('RCP-1') != before


def test_a_genuine_receipt_is_confirmed_with_only_what_the_receipt_already_shows(payment):
    r = APIClient().get(url(payment.receipt_number, v.receipt_code(payment.receipt_number)))
    assert r.status_code == 200
    body = r.json()
    assert body['valid'] is True and body['receipt_number'] == payment.receipt_number
    assert body['amount'] == '10.00' and body['date'] == '2026-12-16' and body['school_name']
    student = payment.student_fee.student
    assert body['student'].split()[0] == student.first_name
    text = str(body)
    assert student.admission_number not in text and (not student.last_name or student.last_name not in text.replace(
        body['student'], ''))
    assert set(body) == {'valid', 'school_name', 'receipt_number', 'amount', 'date', 'student', 'fee_type', 'method'}


def test_the_check_needs_no_login_and_no_school_header(payment):
    c = APIClient()
    assert c.get(url(payment.receipt_number, v.receipt_code(payment.receipt_number))).status_code == 200


def test_wrong_code_and_unknown_number_get_the_same_answer(payment):
    c = APIClient()
    wrong = c.get(url(payment.receipt_number, 'AAAAAAAAAAAA'))
    unknown_number = c.get(url('RCP-NOPE-0001', v.receipt_code('RCP-NOPE-0001')))     # a correctly signed code, no such receipt
    junk = c.get(url('RCP-NOPE-0001', 'x'))
    assert wrong.status_code == unknown_number.status_code == junk.status_code == 404
    assert wrong.json() == unknown_number.json() == junk.json()
    assert wrong.json()['valid'] is False


def test_the_pdf_has_the_qr_and_the_code(payment):
    pdf = generate_receipt_pdf(payment)
    assert pdf.startswith(b'%PDF') and pdf.count(b'/Subtype /Image') >= 1
    text = content(pdf)
    assert v.receipt_code(payment.receipt_number).encode() in text
    assert b'Scan to verify this receipt' in text


def test_the_qr_points_at_the_configured_page(payment, settings):
    settings.RECEIPT_VERIFICATION_URL = 'https://kaksha.example/verify/receipt/'
    assert v.verify_url(payment.receipt_number) == (
        f'https://kaksha.example/verify/receipt/{payment.receipt_number}/{v.receipt_code(payment.receipt_number)}')
    settings.RECEIPT_VERIFICATION_URL = ''
    settings.CERTIFICATE_VERIFICATION_URL = 'https://kaksha.example/verify'
    assert v.verify_base() == 'https://kaksha.example/verify/receipt'


def test_the_sample_receipt_shows_the_layout_too(org_a):
    assert generate_sample_receipt_pdf(org_a).count(b'/Subtype /Image') >= 1


def test_mask_name():
    assert v.mask_name('Aarav Kumar Sharma') == 'Aarav K. S.' and v.mask_name('Diya') == 'Diya' and v.mask_name('') == ''


def test_a_receipt_still_downloads_for_the_school(org_a, make_client, payment):
    admin = make_client(org_a, 'school_admin')
    r = admin.get(f'/fees/payments/{payment.pk}/receipt_pdf/')
    assert r.status_code == 200 and r['Content-Type'].startswith('application/pdf')
