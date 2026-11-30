"""
Razorpay Webhook Handlers

Handles webhook events from Razorpay payment gateway.
Events: payment.authorized, payment.captured, payment.failed, refund.processed
"""

import json
import hmac
import hashlib
import logging
from decimal import Decimal
from django.conf import settings
from django.http import JsonResponse, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.db import transaction as db_transaction
from django.utils import timezone

from .models import PaymentTransaction, FeePayment
from .payment_gateway import apply_captured_payment

logger = logging.getLogger(__name__)

# States in which a late payment.failed/authorized event must not overwrite
# the transaction (the money already moved).
FINAL_STATES = ('captured', 'refunded', 'partially_refunded')


def verify_webhook_signature(payload: bytes, signature: str, secret: str) -> bool:
    """
    Verify Razorpay webhook signature.

    Args:
        payload: Request body bytes
        signature: X-Razorpay-Signature header
        secret: Webhook secret

    Returns:
        True if signature is valid, False otherwise
    """
    if not secret or not signature:
        return False
    try:
        generated_signature = hmac.new(
            secret.encode(),
            payload,
            hashlib.sha256
        ).hexdigest()

        return hmac.compare_digest(generated_signature, signature)
    except Exception:
        return False


@csrf_exempt
@require_http_methods(["POST"])
def razorpay_webhook(request):
    """
    Handle Razorpay webhook events.

    Expected events:
    - payment.authorized: Payment authorized but not captured
    - payment.captured: Payment captured successfully
    - payment.failed: Payment failed
    - refund.processed: Refund processed successfully
    """
    # Fail closed: without a configured secret nothing can be authenticated.
    webhook_secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '')
    if not webhook_secret:
        logger.error("RAZORPAY_WEBHOOK_SECRET is not configured; rejecting webhook")
        return JsonResponse({"error": "Webhook not configured"}, status=400)

    signature = request.headers.get('X-Razorpay-Signature')
    if not signature:
        return JsonResponse({"error": "Missing signature"}, status=400)

    if not verify_webhook_signature(request.body, signature, webhook_secret):
        return JsonResponse({"error": "Invalid signature"}, status=400)

    try:
        payload = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    event_type = payload.get('event')
    if not event_type:
        return JsonResponse({"error": "Missing event type"}, status=400)

    body = payload.get('payload') or {}
    if event_type.startswith('refund.'):
        entity = (body.get('refund') or {}).get('entity') or {}
    else:
        entity = (body.get('payment') or {}).get('entity') or {}

    handlers = {
        'payment.authorized': handle_payment_authorized,
        'payment.captured': handle_payment_captured,
        'payment.failed': handle_payment_failed,
        'refund.processed': handle_refund_processed,
    }

    handler = handlers.get(event_type)
    if not handler:
        return JsonResponse({"status": "ignored", "event": event_type})

    try:
        result = handler(entity)
        return JsonResponse(result)
    except Exception:
        # Log the detail, return 200 without it (no internals to callers)
        logger.exception("Razorpay webhook handler failed for %s", event_type)
        return JsonResponse({
            "error": "Processing failed",
            "status": "error",
            "event": event_type
        }, status=200)


def _get_transaction(order_id):
    return PaymentTransaction.objects.select_for_update().get(razorpay_order_id=order_id)


def handle_payment_authorized(payment_entity: dict) -> dict:
    """Payment is authorized but not yet captured."""
    order_id = payment_entity.get('order_id')
    payment_id = payment_entity.get('id')

    with db_transaction.atomic():
        try:
            transaction = _get_transaction(order_id)
        except PaymentTransaction.DoesNotExist:
            return {"status": "error", "message": "Transaction not found"}

        # never regress a captured/refunded payment
        if transaction.status not in FINAL_STATES:
            transaction.razorpay_payment_id = payment_id
            transaction.status = 'authorized'
            transaction.save()

    return {
        "status": "success",
        "message": "Payment authorized",
        "transaction_id": str(transaction.id)
    }


def handle_payment_captured(payment_entity: dict) -> dict:
    """Payment has been successfully captured."""
    order_id = payment_entity.get('order_id')
    payment_id = payment_entity.get('id')
    amount_paise = payment_entity.get('amount', 0) or 0
    amount = (Decimal(str(amount_paise)) / 100).quantize(Decimal('0.01'))

    with db_transaction.atomic():
        try:
            transaction = _get_transaction(order_id)
        except PaymentTransaction.DoesNotExist:
            return {"status": "error", "message": "Transaction not found"}

        if transaction.status == 'captured' and transaction.fee_payment_id:
            return {
                "status": "success",
                "message": "Payment already captured",
                "transaction_id": str(transaction.id)
            }

        if transaction.status in ('refunded', 'partially_refunded'):
            return {"status": "success", "message": "Payment already processed",
                    "transaction_id": str(transaction.id)}

        # The gateway amount must be what we asked for.
        if amount != transaction.amount:
            transaction.razorpay_payment_id = payment_id or transaction.razorpay_payment_id
            transaction.error_code = 'AMOUNT_MISMATCH'
            transaction.error_description = (
                f'Captured amount {amount} differs from order amount {transaction.amount}; needs manual review.'
            )
            transaction.save()
            return {
                "status": "error",
                "message": "Captured amount does not match the order amount",
                "transaction_id": str(transaction.id)
            }

        transaction.razorpay_payment_id = payment_id
        transaction.status = 'captured'
        transaction.payment_completed_at = timezone.now()
        transaction.save()

        if not transaction.fee_payment_id:
            fee_payment = apply_captured_payment(
                transaction,
                remarks=f"Online payment via Razorpay - Order: {order_id}",
            )
            if fee_payment is None:
                return {
                    "status": "error",
                    "message": "Captured amount exceeds the balance due; needs manual review",
                    "transaction_id": str(transaction.id)
                }

    return {
        "status": "success",
        "message": "Payment captured",
        "transaction_id": str(transaction.id),
        "fee_payment_id": str(transaction.fee_payment_id)
    }


def handle_payment_failed(payment_entity: dict) -> dict:
    """Payment has failed (never overwrites a payment that already succeeded)."""
    order_id = payment_entity.get('order_id')
    payment_id = payment_entity.get('id')
    error_code = payment_entity.get('error_code') or ''
    error_description = payment_entity.get('error_description') or ''

    with db_transaction.atomic():
        try:
            transaction = _get_transaction(order_id)
        except PaymentTransaction.DoesNotExist:
            return {"status": "error", "message": "Transaction not found"}

        if transaction.status in FINAL_STATES or transaction.fee_payment_id:
            return {
                "status": "success",
                "message": "Ignored: payment already completed",
                "transaction_id": str(transaction.id)
            }

        transaction.razorpay_payment_id = payment_id or transaction.razorpay_payment_id
        transaction.status = 'failed'
        transaction.error_code = error_code[:50]
        transaction.error_description = error_description
        transaction.save()

    return {
        "status": "success",
        "message": "Payment failure recorded",
        "transaction_id": str(transaction.id)
    }


def handle_refund_processed(refund_entity: dict) -> dict:
    """Refund has been processed; amounts accumulate across refunds."""
    payment_id = refund_entity.get('payment_id')
    refund_id = refund_entity.get('id')
    amount_paise = refund_entity.get('amount', 0) or 0
    amount = (Decimal(str(amount_paise)) / 100).quantize(Decimal('0.01'))

    with db_transaction.atomic():
        try:
            transaction = PaymentTransaction.objects.select_for_update().get(
                razorpay_payment_id=payment_id
            )
        except (PaymentTransaction.DoesNotExist, PaymentTransaction.MultipleObjectsReturned):
            return {"status": "error", "message": "Transaction not found"}

        refunds = dict(transaction.metadata.get('refunds', {}))
        if refund_id and refund_id in refunds:
            # already counted (recorded by initiate_refund, or a webhook retry)
            return {
                "status": "success",
                "message": "Refund already recorded",
                "transaction_id": str(transaction.id),
                "refund_amount": str(transaction.refund_amount)
            }
        if refund_id:
            refunds[refund_id] = str(amount)
            transaction.metadata = {**transaction.metadata, 'refunds': refunds}
            transaction.refund_id = refund_id

        transaction.refund_amount = min(transaction.refund_amount + amount, transaction.amount)
        if transaction.refund_amount >= transaction.amount:
            transaction.status = 'refunded'
        else:
            transaction.status = 'partially_refunded'
        transaction.save()

    return {
        "status": "success",
        "message": "Refund processed",
        "transaction_id": str(transaction.id),
        "refund_amount": str(transaction.refund_amount)
    }
