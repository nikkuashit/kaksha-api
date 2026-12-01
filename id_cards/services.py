"""ID card issuing helpers (card numbers, creation, print/reissue/revoke)."""
import logging

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import IDCard

logger = logging.getLogger(__name__)

CARD_PREFIX = 'KAK'
_MAX_ATTEMPTS = 8


def _next_number(organization_id, year):
    prefix = f'{CARD_PREFIX}-{year}-'
    last = 0
    for number in IDCard.all_objects.filter(
        organization_id=organization_id, card_number__startswith=prefix
    ).values_list('card_number', flat=True):
        tail = number[len(prefix):]
        if tail.isdigit():
            last = max(last, int(tail))
    return f'{prefix}{last + 1:04d}'


def issue_card(student):
    """
    Create a ready_to_print card for `student`, or return the existing active
    one (idempotent). Race-safe: the unique constraints decide, we retry with
    a fresh number on a collision.
    """
    if student.organization_id is None:
        return None
    for _ in range(_MAX_ATTEMPTS):
        existing = IDCard.all_objects.filter(student=student, status__in=IDCard.ACTIVE_STATUSES).first()
        if existing:
            return existing
        number = _next_number(student.organization_id, timezone.now().year)
        try:
            with transaction.atomic():
                return IDCard.all_objects.create(
                    organization_id=student.organization_id,
                    student=student,
                    card_number=number,
                    academic_year_id=student.academic_year_id,
                    section_id=student.current_section_id,
                )
        except IntegrityError:
            continue  # number taken (or active card created concurrently): retry
    raise RuntimeError('Could not allocate an ID card number')


def mark_printed(card, user=None):
    if card.status not in IDCard.ACTIVE_STATUSES:
        return False
    card.status = IDCard.STATUS_PRINTED
    card.printed_at = timezone.now()
    card.printed_by = user if getattr(user, 'is_authenticated', False) else None
    card.print_count += 1
    card.save(update_fields=['status', 'printed_at', 'printed_by', 'print_count'])
    return True


def revoke(card):
    if card.status not in IDCard.ACTIVE_STATUSES:
        return False
    card.status = IDCard.STATUS_REVOKED
    card.revoked_at = timezone.now()
    card.save(update_fields=['status', 'revoked_at'])
    return True


def reissue(card):
    """Replace an active card (e.g. lost) with a new ready_to_print one."""
    with transaction.atomic():
        card.status = IDCard.STATUS_REPLACED
        card.revoked_at = timezone.now()
        card.save(update_fields=['status', 'revoked_at'])
        new = issue_card(card.student)
        card.replaced_by = new
        card.save(update_fields=['replaced_by'])
    return new
