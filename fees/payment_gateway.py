"""
Payment Gateway Integration - Razorpay

Handles Razorpay payment order creation, verification, and refunds.
"""

import razorpay
import hmac
import logging
import hashlib
from decimal import Decimal
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction as db_transaction
from django.utils import timezone
from typing import Dict, Optional

from .models import PaymentTransaction, StudentFee, FeePayment

logger = logging.getLogger(__name__)


def apply_captured_payment(transaction, created_by=None, remarks=''):
    """
    Record the FeePayment for a captured transaction (inside the caller's
    atomic block). If the fee can no longer take that amount (e.g. it was
    paid in cash meanwhile) nothing is recorded, the transaction is flagged
    for manual review and None is returned.
    """
    try:
        with db_transaction.atomic():
            fee_payment = FeePayment.objects.create(
                student_fee=transaction.student_fee,
                amount=transaction.amount,
                payment_date=timezone.now().date(),
                payment_method='online',
                transaction_id=transaction.razorpay_payment_id,
                remarks=remarks,
                created_by=created_by,
            )
    except DjangoValidationError:
        transaction.error_code = 'OVERPAYMENT'
        transaction.error_description = 'Captured amount exceeds the balance due; needs manual review.'
        transaction.save()
        return None
    transaction.fee_payment = fee_payment
    transaction.save()
    return fee_payment


class RazorpayService:
    """
    Service class for Razorpay payment gateway integration.
    """

    def __init__(self):
        """Initialize Razorpay client with API credentials."""
        self.client = razorpay.Client(
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET)
        )

    def create_order(
        self,
        student_fee: StudentFee,
        amount: Decimal,
        receipt_prefix: str = "FEE"
    ) -> PaymentTransaction:
        """
        Create a Razorpay order for fee payment.

        Args:
            student_fee: StudentFee instance
            amount: Amount to charge in rupees
            receipt_prefix: Prefix for receipt number

        Returns:
            PaymentTransaction instance
        """
        # Convert amount to paise (Razorpay expects amount in smallest currency unit)
        amount_paise = int(amount * 100)

        # Generate receipt number
        receipt = f"{receipt_prefix}-{student_fee.id}"

        # Create metadata
        metadata = {
            "student_id": str(student_fee.student.id),
            "student_name": student_fee.student.full_name,
            "student_admission_number": student_fee.student.admission_number,
            "fee_type": student_fee.fee_structure.fee_type.name,
            "grade": student_fee.fee_structure.grade.name,
            "academic_year": student_fee.academic_year.name,
        }

        try:
            # Create Razorpay order
            razorpay_order = self.client.order.create({
                "amount": amount_paise,
                "currency": "INR",
                "receipt": receipt,
                "notes": metadata
            })

            # Create PaymentTransaction record
            transaction = PaymentTransaction.objects.create(
                student_fee=student_fee,
                razorpay_order_id=razorpay_order['id'],
                amount=amount,
                currency='INR',
                status='created',
                metadata=metadata
            )

            return transaction

        except razorpay.errors.BadRequestError:
            logger.exception("Razorpay order creation failed")
            raise ValueError("Failed to create the payment order")

    def verify_payment_signature(
        self,
        razorpay_order_id: str,
        razorpay_payment_id: str,
        razorpay_signature: str
    ) -> bool:
        """
        Verify Razorpay payment signature.

        Args:
            razorpay_order_id: Razorpay order ID
            razorpay_payment_id: Razorpay payment ID
            razorpay_signature: Razorpay signature

        Returns:
            True if signature is valid, False otherwise
        """
        try:
            # Generate signature
            message = f"{razorpay_order_id}|{razorpay_payment_id}"
            generated_signature = hmac.new(
                settings.RAZORPAY_KEY_SECRET.encode(),
                message.encode(),
                hashlib.sha256
            ).hexdigest()

            # Compare signatures
            return hmac.compare_digest(generated_signature, razorpay_signature)

        except Exception:
            return False

    def verify_and_capture_payment(
        self,
        razorpay_order_id: str,
        razorpay_payment_id: str,
        razorpay_signature: str,
        created_by=None,
        transaction: Optional[PaymentTransaction] = None,
    ) -> Dict:
        """
        Verify payment signature and capture payment.

        Only a payment that Razorpay itself reports as captured (or that we
        capture from the authorized state) becomes a FeePayment. A bad
        signature never changes the transaction, so a stranger cannot fail
        somebody else's pending order.

        Args:
            razorpay_order_id: Razorpay order ID
            razorpay_payment_id: Razorpay payment ID
            razorpay_signature: Razorpay signature
            created_by: UserProfile who is processing the payment
            transaction: already authorised/scoped PaymentTransaction (the
                view passes it); looked up by order id when omitted.
        """
        if transaction is None:
            try:
                transaction = PaymentTransaction.objects.get(
                    razorpay_order_id=razorpay_order_id
                )
            except PaymentTransaction.DoesNotExist:
                raise ValueError("Transaction not found")
        elif transaction.razorpay_order_id != razorpay_order_id:
            raise ValueError("Transaction not found")

        # Already fully processed
        if transaction.status == 'captured' and transaction.fee_payment_id:
            return {
                "success": True,
                "transaction": transaction,
                "fee_payment": transaction.fee_payment,
                "message": "Payment already verified and captured"
            }

        if not self.verify_payment_signature(
            razorpay_order_id,
            razorpay_payment_id,
            razorpay_signature
        ):
            raise ValueError("Invalid payment signature")

        try:
            payment_details = self.client.payment.fetch(razorpay_payment_id)

            if payment_details.get('order_id') not in (None, razorpay_order_id):
                raise ValueError("Payment does not belong to this order")

            expected_paise = int((transaction.amount * 100).to_integral_value())
            if payment_details.get('amount') not in (None, expected_paise):
                raise ValueError("Payment amount does not match the order")

            payment_status = payment_details.get('status')
            if payment_status == 'authorized':
                payment_details = self.client.payment.capture(
                    razorpay_payment_id,
                    payment_details['amount']
                )
                payment_status = payment_details.get('status')

            if payment_status != 'captured':
                raise ValueError("Payment has not been captured")
        except razorpay.errors.BadRequestError:
            logger.exception("Razorpay capture failed for order %s", razorpay_order_id)
            raise ValueError("Payment capture failed")

        with db_transaction.atomic():
            transaction = PaymentTransaction.objects.select_for_update().get(pk=transaction.pk)
            if transaction.fee_payment_id:
                return {
                    "success": True,
                    "transaction": transaction,
                    "fee_payment": transaction.fee_payment,
                    "message": "Payment already verified and captured"
                }
            transaction.razorpay_payment_id = razorpay_payment_id
            transaction.razorpay_signature = razorpay_signature
            transaction.status = 'captured'
            transaction.payment_completed_at = timezone.now()
            transaction.save()

            fee_payment = apply_captured_payment(
                transaction,
                created_by=created_by,
                remarks=f"Online payment via Razorpay - Order: {razorpay_order_id}",
            )

        if fee_payment is None:
            raise ValueError("Payment captured but exceeds the balance due; contact the school office")
        return {
            "success": True,
            "transaction": transaction,
            "fee_payment": fee_payment,
            "message": "Payment verified and captured successfully"
        }

    def initiate_refund(
        self,
        transaction_id: str,
        amount: Optional[Decimal] = None,
        reason: str = ""
    ) -> Dict:
        """
        Initiate refund for a payment.

        Args:
            transaction_id: PaymentTransaction ID (UUID)
            amount: Amount to refund (None for full refund)
            reason: Reason for refund

        Returns:
            Dict with refund details
        """
        # Get transaction
        try:
            transaction = PaymentTransaction.objects.get(id=transaction_id)
        except PaymentTransaction.DoesNotExist:
            raise ValueError("Transaction not found")

        # Validate transaction can be refunded
        if not transaction.can_refund:
            raise ValueError("Transaction cannot be refunded")
        if amount is not None and amount <= 0:
            raise ValueError("Refund amount must be greater than zero")

        # Calculate refund amount
        if amount is None:
            refund_amount = transaction.amount - transaction.refund_amount
        else:
            refund_amount = amount

        # Validate refund amount
        available_for_refund = transaction.amount - transaction.refund_amount
        if refund_amount > available_for_refund:
            raise ValueError(
                f"Refund amount ₹{refund_amount} exceeds available amount ₹{available_for_refund}"
            )

        try:
            # Convert to paise
            refund_amount_paise = int(refund_amount * 100)

            # Create refund via Razorpay
            refund = self.client.payment.refund(
                transaction.razorpay_payment_id,
                {
                    "amount": refund_amount_paise,
                    "notes": {
                        "reason": reason,
                        "transaction_id": str(transaction.id)
                    }
                }
            )

            # Update transaction
            transaction.refund_amount += refund_amount
            transaction.refund_id = refund['id']
            transaction.refund_reason = reason
            # remember per-refund amounts so refund.processed webhooks that
            # repeat this refund are not counted twice
            refunds = dict(transaction.metadata.get('refunds', {}))
            refunds[refund['id']] = str(refund_amount)
            transaction.metadata = {**transaction.metadata, 'refunds': refunds}

            # Update status
            if transaction.refund_amount >= transaction.amount:
                transaction.status = 'refunded'
            else:
                transaction.status = 'partially_refunded'

            transaction.save()

            # Update fee payment if linked
            if transaction.fee_payment:
                # Note: You may want to handle this differently based on requirements
                # For now, we're not modifying the FeePayment record
                # In production, you might want to create a separate refund record
                pass

            return {
                "success": True,
                "transaction": transaction,
                "refund_id": refund['id'],
                "refund_amount": refund_amount,
                "message": f"Refund of ₹{refund_amount} initiated successfully"
            }

        except razorpay.errors.BadRequestError:
            logger.exception("Razorpay refund failed")
            raise ValueError("Refund failed")

    def get_payment_details(self, razorpay_payment_id: str) -> Dict:
        """
        Fetch payment details from Razorpay.

        Args:
            razorpay_payment_id: Razorpay payment ID

        Returns:
            Payment details dict
        """
        try:
            return self.client.payment.fetch(razorpay_payment_id)
        except razorpay.errors.BadRequestError as e:
            raise ValueError(f"Failed to fetch payment details: {str(e)}")

    def get_order_details(self, razorpay_order_id: str) -> Dict:
        """
        Fetch order details from Razorpay.

        Args:
            razorpay_order_id: Razorpay order ID

        Returns:
            Order details dict
        """
        try:
            return self.client.order.fetch(razorpay_order_id)
        except razorpay.errors.BadRequestError as e:
            raise ValueError(f"Failed to fetch order details: {str(e)}")


# Create singleton instance
razorpay_service = RazorpayService()
