"""Online payments (Razorpay): gateway endpoints and webhooks. Razorpay is mocked."""
import hashlib
import hmac
import json
from decimal import Decimal
from unittest import mock

import pytest
from django.test import override_settings

from fees.models import FeePayment, PaymentTransaction
from fees.payment_gateway import razorpay_service
from tests.bugfix.money_helpers import link_parent, make_fee

pytestmark = pytest.mark.django_db

SECRET = 'test-secret'
WH_SECRET = 'wh-secret'


@pytest.fixture(autouse=True)
def rzp(settings):
    settings.RAZORPAY_KEY_ID = 'rzp_test_key'
    settings.RAZORPAY_KEY_SECRET = SECRET
    settings.RAZORPAY_WEBHOOK_SECRET = WH_SECRET
    client = mock.MagicMock()
    client.order.create.side_effect = lambda d: {'id': f'order_{abs(hash(d["receipt"] + str(d["amount"]))) % 10**8}x{client.order.create.call_count}'}
    with mock.patch.object(razorpay_service, 'client', client):
        yield client


def sign(order, pay):
    return hmac.new(SECRET.encode(), f'{order}|{pay}'.encode(), hashlib.sha256).hexdigest()


@pytest.fixture
def fee(org_a):
    return make_fee(org_a, amount='1000.00')


def make_txn(fee, amount='500.00', status='created', order='order_1'):
    return PaymentTransaction.objects.create(
        student_fee=fee, razorpay_order_id=order, amount=Decimal(amount), status=status)


# ---- create order ------------------------------------------------------------

def test_create_order_happy_path_with_parent_contact(org_a, make_client, fee):
    parent = make_client(org_a, 'parent')
    link_parent(org_a, parent.profile, fee.student)
    r = parent.post('/fees/payment-gateway/create_payment_order/',
                    {'student_fee_id': str(fee.id), 'amount': '250.50'}, format='json')
    assert r.status_code == 201, r.content
    body = r.json()
    assert body['razorpay_key'] == 'rzp_test_key'
    assert body['order_id']
    assert body['student_email'] == 'par@example.com'
    assert PaymentTransaction.objects.count() == 1


def test_create_order_no_orphan_when_view_fails(org_a, make_client, fee, rzp):
    admin = make_client(org_a, 'school_admin')
    with mock.patch('fees.views.settings') as s:
        type(s).RAZORPAY_KEY_ID = mock.PropertyMock(side_effect=RuntimeError('boom'))
        r = admin.post('/fees/payment-gateway/create_payment_order/',
                       {'student_fee_id': str(fee.id)}, format='json')
    assert r.status_code >= 500 or r.status_code == 502
    assert PaymentTransaction.objects.filter(status='created').count() == 0


def test_create_order_other_child_or_tenant(org_a, org_b, make_client, fee):
    parent = make_client(org_a, 'parent')  # not linked to fee.student
    r = parent.post('/fees/payment-gateway/create_payment_order/', {'student_fee_id': str(fee.id)}, format='json')
    assert r.status_code == 404
    admin_b = make_client(org_b, 'school_admin')
    r = admin_b.post('/fees/payment-gateway/create_payment_order/', {'student_fee_id': str(fee.id)}, format='json')
    assert r.status_code == 404
    assert PaymentTransaction.objects.count() == 0
    teacher = make_client(org_a, 'school_staff')
    assert teacher.post('/fees/payment-gateway/create_payment_order/', {'student_fee_id': str(fee.id)}, format='json').status_code == 403


@pytest.mark.parametrize('payload', [
    {'student_fee_id': 'not-a-uuid'},
])
def test_create_order_malformed_id(org_a, make_client, payload):
    admin = make_client(org_a, 'school_admin')
    assert admin.post('/fees/payment-gateway/create_payment_order/', payload, format='json').status_code in (400, 404)


@pytest.mark.parametrize('amount', ['abc', '-5', '0', 'NaN', 'Infinity', '5000', '1.234'])
def test_create_order_bad_amount(org_a, make_client, fee, amount):
    admin = make_client(org_a, 'school_admin')
    r = admin.post('/fees/payment-gateway/create_payment_order/',
                   {'student_fee_id': str(fee.id), 'amount': amount}, format='json')
    assert r.status_code == 400, amount
    assert PaymentTransaction.objects.count() == 0


# ---- verify ------------------------------------------------------------------

def test_verify_captures_only_when_razorpay_says_captured(org_a, make_client, fee, rzp):
    admin = make_client(org_a, 'school_admin')
    make_txn(fee)
    rzp.payment.fetch.return_value = {'status': 'created', 'order_id': 'order_1', 'amount': 50000}
    r = admin.post('/fees/payment-gateway/verify_payment/', {
        'razorpay_order_id': 'order_1', 'razorpay_payment_id': 'pay_1',
        'razorpay_signature': sign('order_1', 'pay_1')}, format='json')
    assert r.status_code == 400
    assert FeePayment.objects.count() == 0
    assert PaymentTransaction.objects.get().status == 'created'

    rzp.payment.fetch.return_value = {'status': 'captured', 'order_id': 'order_1', 'amount': 50000}
    r = admin.post('/fees/payment-gateway/verify_payment/', {
        'razorpay_order_id': 'order_1', 'razorpay_payment_id': 'pay_1',
        'razorpay_signature': sign('order_1', 'pay_1')}, format='json')
    assert r.status_code == 200, r.content
    assert r.json()['balance_due'] == '500.00'
    assert FeePayment.objects.count() == 1


def test_verify_captures_authorized_payment(org_a, make_client, fee, rzp):
    admin = make_client(org_a, 'school_admin')
    make_txn(fee, status='authorized')  # after the payment.authorized webhook
    rzp.payment.fetch.return_value = {'status': 'authorized', 'order_id': 'order_1', 'amount': 50000}
    rzp.payment.capture.return_value = {'status': 'captured'}
    r = admin.post('/fees/payment-gateway/verify_payment/', {
        'razorpay_order_id': 'order_1', 'razorpay_payment_id': 'pay_1',
        'razorpay_signature': sign('order_1', 'pay_1')}, format='json')
    assert r.status_code == 200, r.content
    rzp.payment.capture.assert_called_once()
    assert PaymentTransaction.objects.get().status == 'captured'


def test_bad_signature_does_not_fail_someone_elses_order(org_a, make_client, fee):
    other_parent = make_client(org_a, 'parent')
    make_txn(fee)
    r = other_parent.post('/fees/payment-gateway/verify_payment/', {
        'razorpay_order_id': 'order_1', 'razorpay_payment_id': 'p', 'razorpay_signature': 'bad'}, format='json')
    assert r.status_code == 404
    admin = make_client(org_a, 'school_admin')
    r = admin.post('/fees/payment-gateway/verify_payment/', {
        'razorpay_order_id': 'order_1', 'razorpay_payment_id': 'p', 'razorpay_signature': 'bad'}, format='json')
    assert r.status_code == 400
    assert PaymentTransaction.objects.get().status == 'created'


def test_payment_status_scoped(org_a, org_b, make_client, fee):
    txn = make_txn(fee)
    parent = make_client(org_a, 'parent')
    assert parent.get(f'/fees/payment-gateway/{txn.id}/get_payment_status/').status_code == 404
    link_parent(org_a, parent.profile, fee.student)
    assert parent.get(f'/fees/payment-gateway/{txn.id}/get_payment_status/').status_code == 200
    assert make_client(org_b, 'school_admin').get(f'/fees/payment-gateway/{txn.id}/get_payment_status/').status_code == 404
    assert make_client(org_a, 'school_admin').get('/fees/payment-gateway/not-a-uuid/get_payment_status/').status_code == 404


# ---- refunds -----------------------------------------------------------------

def test_refund_permissions_and_partial_sequence(org_a, org_b, make_client, fee, rzp):
    txn = make_txn(fee, amount='500.00', status='captured')
    txn.razorpay_payment_id = 'pay_1'
    txn.save()
    url = f'/fees/payment-gateway/{txn.id}/initiate_refund/'
    assert make_client(org_a, 'school_staff', is_staff=True).post(url, {}, format='json').status_code == 403
    assert make_client(org_a, 'parent').post(url, {}, format='json').status_code == 403
    assert make_client(org_b, 'school_admin').post(url, {}, format='json').status_code == 404
    admin = make_client(org_a, 'school_admin')
    rzp.payment.refund.side_effect = [{'id': 'rfnd_1'}, {'id': 'rfnd_2'}]
    assert admin.post(url, {'amount': '-1'}, format='json').status_code == 400
    assert admin.post(url, {'amount': 'x'}, format='json').status_code == 400
    r = admin.post(url, {'amount': '100'}, format='json')
    assert r.status_code == 200, r.content
    assert r.json()['transaction_status'] == 'partially_refunded'
    r = admin.post(url, {'amount': '150'}, format='json')  # second partial refund
    assert r.status_code == 200, r.content
    txn.refresh_from_db()
    assert txn.refund_amount == Decimal('250.00')
    assert admin.post(url, {'amount': '400'}, format='json').status_code == 400


# ---- webhooks ----------------------------------------------------------------

def post_webhook(client, payload, secret=WH_SECRET, sig=None):
    body = json.dumps(payload).encode()
    headers = {}
    if sig is None and secret is not None:
        sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if sig is not None:
        headers['HTTP_X_RAZORPAY_SIGNATURE'] = sig
    return client.generic('POST', '/fees/webhooks/razorpay/', body, content_type='application/json', **headers)


def event(name, **entity):
    return {'event': name, 'payload': {'payment': {'entity': entity}}}


def test_webhook_fails_closed_without_secret(anon_client, fee, settings):
    settings.RAZORPAY_WEBHOOK_SECRET = ''
    make_txn(fee)
    payload = event('payment.captured', id='pay_1', order_id='order_1', amount=50000)
    # signature computed with the empty secret must NOT be accepted
    r = post_webhook(anon_client, payload, secret='')
    assert r.status_code == 400
    assert FeePayment.objects.count() == 0
    assert post_webhook(anon_client, payload, secret=None).status_code == 400


def test_webhook_captured_and_amount_mismatch(anon_client, fee):
    make_txn(fee, amount='500.00')
    r = post_webhook(anon_client, event('payment.captured', id='pay_1', order_id='order_1', amount=99999))
    assert r.json()['status'] == 'error'
    assert FeePayment.objects.count() == 0
    assert PaymentTransaction.objects.get().error_code == 'AMOUNT_MISMATCH'
    r = post_webhook(anon_client, event('payment.captured', id='pay_1', order_id='order_1', amount=50000))
    assert r.json()['status'] == 'success'
    assert FeePayment.objects.get().amount == Decimal('500.00')


def test_webhook_failed_does_not_overwrite_captured(anon_client, fee):
    make_txn(fee, status='captured')
    post_webhook(anon_client, event('payment.failed', id='pay_2', order_id='order_1', error_code='X'))
    assert PaymentTransaction.objects.get().status == 'captured'


def test_webhook_refund_accumulates(anon_client, fee):
    t = make_txn(fee, amount='500.00', status='captured')
    t.razorpay_payment_id = 'pay_1'
    t.save()
    for rid, amt in (('rfnd_1', 2000), ('rfnd_2', 3000), ('rfnd_2', 3000)):  # last is a retry
        post_webhook(anon_client, {'event': 'refund.processed', 'payload': {
            'refund': {'entity': {'id': rid, 'payment_id': 'pay_1', 'amount': amt}}}})
    t.refresh_from_db()
    assert t.refund_amount == Decimal('50.00')
    assert t.status == 'partially_refunded'


def test_webhook_error_hides_internals(anon_client, fee):
    make_txn(fee)
    with mock.patch('fees.webhooks.handle_payment_failed', side_effect=RuntimeError('secret detail')):
        # handlers dict is built per request, so patch works
        r = post_webhook(anon_client, event('payment.failed', id='p', order_id='order_1'))
    assert 'secret detail' not in r.content.decode()
