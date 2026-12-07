import logging

from django.db.models.signals import post_save
from django.dispatch import receiver

from academics.models import Student
from . import services

logger = logging.getLogger(__name__)

INACTIVE_STATUSES = ('inactive', 'transferred', 'dropped', 'graduated')


@receiver(post_save, sender=Student, dispatch_uid='id_cards_student_post_save')
def student_saved(sender, instance, created, raw=False, **kwargs):
    """Issue a card at admission; revoke it when the student leaves."""
    if raw or getattr(instance, '_skip_id_card_signal', False):
        return
    try:
        if created:
            if instance.status == 'active':
                services.issue_card(instance)
        elif instance.status in INACTIVE_STATUSES or getattr(instance, 'deleted_at', None):
            from .models import IDCard
            for card in IDCard.all_objects.filter(student=instance, status__in=IDCard.ACTIVE_STATUSES):
                services.revoke(card)
    except Exception:
        # Never break admission because of ID card problems.
        logger.exception('ID card hook failed for student %s', instance.pk)
