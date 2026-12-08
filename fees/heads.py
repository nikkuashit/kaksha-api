"""Helpers for fee heads: default heads, guessing a head for a FeeType, receipt prefix."""
from .models_heads import FeeHead, ReceiptTemplate

DEFAULT_HEADS = [
    ('tuition', 'Tuition', 'TUI'),
    ('admission', 'Admission', 'ADM'),
    ('exam', 'Exam', 'EXM'),
    ('transport', 'Transport', 'TRN'),
    ('uniform', 'Uniform', 'UNI'),
]
KEYWORDS = {
    'tuition': ('tuition', 'tution', 'school fee', 'academic'),
    'admission': ('admission', 'registration', 'enrol'),
    'exam': ('exam', 'test'),
    'transport': ('transport', 'bus', 'van'),
    'uniform': ('uniform', 'dress', 'kit'),
}
DEFAULT_PREFIX = 'RCP'


def ensure_default_heads(organization):
    """Create the default heads for a school that has none yet. Returns the head list."""
    if organization is None:
        return []
    existing = FeeHead.all_objects.filter(organization=organization)
    if not existing.exists():
        for kind, name, code in DEFAULT_HEADS:
            FeeHead.all_objects.get_or_create(
                organization=organization, code=code, defaults={'name': name, 'kind': kind})
    return list(FeeHead.all_objects.filter(organization=organization))


def guess_kind(fee_type):
    text = f"{fee_type.name} {fee_type.code}".lower()
    for kind, words in KEYWORDS.items():
        if any(w in text for w in words):
            return kind
    return 'custom'


def head_for_fee_type(fee_type):
    """The head a fee type's structures belong to (created on demand)."""
    org = fee_type.organization
    kind = guess_kind(fee_type)
    if kind != 'custom':
        code = dict((k, c) for k, _, c in DEFAULT_HEADS)[kind]
        name = dict((k, n) for k, n, _ in DEFAULT_HEADS)[kind]
        head, _ = FeeHead.all_objects.get_or_create(
            organization=org, code=code, defaults={'name': name, 'kind': kind})
        return head
    code = (fee_type.code or fee_type.name)[:20].upper()
    head, _ = FeeHead.all_objects.get_or_create(
        organization=org, code=code, defaults={'name': fee_type.name[:100], 'kind': 'custom'})
    return head


def receipt_prefix(organization, fee_head=None):
    """Series for a new receipt: head series, else school prefix, else RCP."""
    if fee_head is not None and fee_head.receipt_series:
        return fee_head.receipt_series
    if organization is not None:
        tpl = ReceiptTemplate.all_objects.filter(organization=organization).first()
        if tpl and tpl.numbering_prefix:
            return tpl.numbering_prefix
    return DEFAULT_PREFIX
