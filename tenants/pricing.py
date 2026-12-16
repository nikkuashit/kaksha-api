"""
Legacy per-student pricing calculator (database free).

Rule at the default configuration: Rs 10 per active student, plus 18% GST capped at Rs 50.
The configurable engine lives in tenants/pricing_engine.py; this keeps the old pure function
(`calculate_pricing(n)`) with its original response shape, computed by the same maths with the
default configuration (base price only, no modules, no notification tier).
`amount_payable` is always 0 here: billing is not enforced.
"""
from decimal import Decimal

from .pricing_engine import DEFAULT_CONFIG, compute_quote, calculate_pricing_from_quote

PRICE_PER_STUDENT = DEFAULT_CONFIG['base_price_per_student_month']
GST_RATE = DEFAULT_CONFIG['gst_rate']
MAX_GST = DEFAULT_CONFIG['gst_cap']


def calculate_pricing(student_count: int) -> dict:
    count = max(int(student_count), 0)
    flat = calculate_pricing_from_quote(compute_quote(student_count=count))
    flat['amount_payable'] = Decimal('0.00')
    flat['billing_enabled'] = False
    return flat
