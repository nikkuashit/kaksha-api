"""
Subscription pricing calculator.

Formula (per user spec): ₹10/active-student, plus 18% GST capped at ₹50
total GST. No payment gateway is integrated yet, so `amount_payable` is
always 0 - this calculator exists to show what WOULD be billed once
billing is turned on, for planning/display purposes only.
"""
from decimal import Decimal, ROUND_HALF_UP

PRICE_PER_STUDENT = Decimal('10.00')
GST_RATE = Decimal('0.18')
MAX_GST = Decimal('50.00')


def _round(value: Decimal) -> Decimal:
    return value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def calculate_pricing(student_count: int) -> dict:
    """
    Returns a breakdown dict:
      - student_count
      - price_per_student
      - subtotal: student_count * price_per_student
      - gst_rate, gst_amount: 18% of subtotal, capped at MAX_GST
      - calculated_total: subtotal + gst_amount (what billing WOULD charge)
      - amount_payable: always 0 - no payment gateway integrated yet
    """
    count = max(int(student_count), 0)
    subtotal = _round(PRICE_PER_STUDENT * count)
    gst_amount = min(_round(subtotal * GST_RATE), MAX_GST)
    calculated_total = subtotal + gst_amount

    return {
        'student_count': count,
        'price_per_student': PRICE_PER_STUDENT,
        'subtotal': subtotal,
        'gst_rate': GST_RATE,
        'gst_amount': gst_amount,
        'max_gst': MAX_GST,
        'calculated_total': calculated_total,
        'amount_payable': Decimal('0.00'),
        'billing_enabled': False,
    }
