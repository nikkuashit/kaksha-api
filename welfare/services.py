"""
Applying scholarship awards to fee invoices (StudentFee).

Rules
* A scholarship becomes a FeeScholarshipLine (a discount line) on an invoice;
  StudentFee.recalculate_discount() adds the lines to the fee-rule discounts.
* An invoice that has any payment (paid_amount > 0, or status paid) is NEVER
  changed, neither by awarding nor by revoking. Those are reported as skipped.
* percentage: value % of what is still payable before this scholarship, per invoice.
  fixed: value is a TOTAL for the award, handed out over the earliest unpaid
  applicable invoices until used up.
* Only invoices whose due date is inside the scholarship window and whose fee
  head is applicable (no heads selected = all) get a line.
"""
from decimal import Decimal

from django.db import transaction

from fees.models import StudentFee
from .models import FeeScholarshipLine, StudentScholarship

ZERO = Decimal('0.00')


def _locked(fee):
    return fee.paid_amount == 0 and fee.status != 'paid'


def is_eligible(award, fee):
    sch = award.scholarship
    if award.status != 'active' or not sch.is_active or fee.student_id != award.student_id:
        return False
    if sch.valid_from and fee.due_date < sch.valid_from:
        return False
    if sch.valid_to and fee.due_date > sch.valid_to:
        return False
    head_ids = set(sch.applicable_fee_heads.values_list('id', flat=True))
    if head_ids and fee.fee_structure.fee_head_id not in head_ids:
        return False
    return True


def _base_for(award, fee):
    """Amount a scholarship may reduce: the fee minus everything else already deducted."""
    others = sum((l.amount for l in fee.scholarship_lines.exclude(award=award)), ZERO)
    rules = fee.applied_discounts.all()
    rule_total = sum((d.calculate_discount(fee.amount) for d in rules), ZERO)
    return max(ZERO, fee.amount - rule_total - others)


def _already_given(award, exclude_fee=None):
    qs = award.lines.all()
    if exclude_fee is not None:
        qs = qs.exclude(student_fee=exclude_fee)
    return sum((l.amount for l in qs), ZERO)


def compute_amount(award, fee):
    base = _base_for(award, fee)
    if award.scholarship.scholarship_type == 'percentage':
        return min(base, (base * award.effective_value / Decimal(100)).quantize(Decimal('0.01')))
    remaining = max(ZERO, award.effective_value - _already_given(award, fee))
    return min(base, remaining)


def apply_award_to_fee(award, fee):
    """Create/refresh the line. Returns the discount amount, or None when skipped."""
    with transaction.atomic():
        fee = StudentFee.objects.select_for_update().get(pk=fee.pk)
        if not _locked(fee) or not is_eligible(award, fee):
            return None
        amount = compute_amount(award, fee)
        if amount <= 0:
            FeeScholarshipLine.objects.filter(student_fee=fee, award=award).delete()
        else:
            FeeScholarshipLine.objects.update_or_create(
                student_fee=fee, award=award, defaults={'amount': amount})
        fee.recalculate_discount()
        return amount


def apply_award_to_open_fees(award):
    """
    Apply the award to the student's invoices, earliest due first. Returns a summary dict.

    The award's lines on UNPAID invoices are recomputed from scratch, so nothing stale is left
    behind: lines on invoices that are no longer eligible (or belong to another student) are
    dropped, and a fixed-amount award is re-distributed over the earliest unpaid invoices from
    its current value, after subtracting what paid invoices already kept.
    """
    applied, skipped_paid, total = 0, 0, ZERO
    fixed = award.scholarship.scholarship_type == 'fixed'
    with transaction.atomic():
        # Stale lines: on another student's unpaid invoice, or on one that is no longer eligible.
        for line in list(award.lines.select_related('student_fee')):
            fee = StudentFee.objects.select_for_update().get(pk=line.student_fee_id)
            if not _locked(fee):
                continue
            if fee.student_id != award.student_id or not is_eligible(award, fee):
                line.delete()
                fee.recalculate_discount()

        fees = list(StudentFee.objects.filter(student_id=award.student_id).select_related(
            'fee_structure').order_by('due_date', 'created_at'))

        if fixed:
            # Fixed total: clear this award's lines on unpaid invoices, then hand the value out again.
            for fee in fees:
                if _locked(fee) and fee.scholarship_lines.filter(award=award).exists():
                    FeeScholarshipLine.objects.filter(student_fee=fee, award=award).delete()
                    fee.recalculate_discount()

        for fee in fees:
            if not is_eligible(award, fee):
                continue
            if not _locked(fee):
                skipped_paid += 1
                continue
            amount = apply_award_to_fee(award, fee)
            if amount:
                applied += 1
                total += amount
    return {'applied_invoices': applied, 'skipped_paid_invoices': skipped_paid,
            'discount_total': str(total)}


def apply_scholarships_to_fee(fee):
    """Hook used when an invoice is created: apply every active award of the student."""
    total = ZERO
    awards = StudentScholarship.all_objects.filter(
        student_id=fee.student_id, status='active').select_related('scholarship')
    for award in awards:
        total += apply_award_to_fee(award, fee) or ZERO
    return total


def remove_award_lines(award):
    """Take the award's lines off every UNPAID invoice; paid ones keep theirs."""
    removed, kept = 0, 0
    for line in list(award.lines.select_related('student_fee')):
        fee = line.student_fee
        if not _locked(fee):
            kept += 1
            continue
        line.delete()
        fee.recalculate_discount()
        removed += 1
    return {'removed_lines': removed, 'kept_on_paid_invoices': kept}
