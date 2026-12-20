"""Support ticket rules shared by the school side and the company side."""
import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from .models import Ticket, TicketMessage

BODY_MAX = 5000
SUBJECT_MAX = 200
MAX_ACTIVE_PER_SCHOOL = 25

logger = logging.getLogger(__name__)


def due_at_for(priority, created_at):
    return created_at + timedelta(hours=Ticket.FIRST_RESPONSE_HOURS.get(priority, 24))


def is_overdue(ticket, now=None):
    """The first answer is late: still waiting for one, and past the due time."""
    now = now or timezone.now()
    return bool(ticket.status == 'open' and ticket.first_response_at is None and ticket.due_at and ticket.due_at < now)


def clean_body(value):
    text = str(value or '').strip()
    if not text:
        return None, 'Please write your message.'
    if len(text) > BODY_MAX:
        return None, f'Please keep it under {BODY_MAX} characters.'
    return text, None


def add_message(ticket, kind, body, user=None, name=''):
    msg = TicketMessage.objects.create(ticket=ticket, kind=kind, body=body, author=user,
                                       author_name=name or (user.get_full_name() or user.get_username() if user else ''))
    Ticket.objects.filter(pk=ticket.pk).update(updated_at=timezone.now())
    return msg


def email_school_reply(ticket, body):
    """Tell the person who asked that Kaksha answered. Best effort: a mail problem never blocks the reply."""
    if not ticket.requester_email:
        return False
    base = (getattr(settings, 'FRONTEND_URL', '') or '').split(',')[0].strip().rstrip('/')
    link = f'\n\nOpen the conversation: {base}/admin/support' if base else ''
    try:
        send_mail(f'Kaksha support: reply to {ticket.number}', f'{body}{link}', getattr(settings, 'DEFAULT_FROM_EMAIL', None),
                  [ticket.requester_email], fail_silently=False)
        return True
    except Exception:
        logger.exception('Support reply for %s saved but the email to %s failed', ticket.number, ticket.requester_email)
        return False
