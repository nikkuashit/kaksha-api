"""
Fee reminders: the ONE path that tells parents a fee is coming due or late.

Stages (per StudentFee, relative to ``today``):

* ``before_N``   - N days before the due date, for each N > 0 in ``days_before_due``
* ``due_today``  - on the due date (``0`` in ``days_before_due``)
* ``overdue_D``  - D = k * overdue_every_days days past due, k = 1..max_overdue_reminders

A fee gets at most one stage per run, always the most current one that has not
been sent yet, so a missed cron day catches up instead of skipping a reminder
(e.g. with [3, 0] a fee due in 2 days still gets ``before_3`` if it was never
sent). Idempotency comes from FeeReminderLog's unique (fee, stage, channel).

Channels: in-app + push go through notifications.push.notify_and_push (push is
a no-op when Firebase is not configured). SMS and email are only RECORDED as
SMSLog/EmailLog rows with status 'sent' -- exactly like communications' send_bulk
-- because no SMS/email provider is wired yet. Nothing leaves the server for
those two channels, and the UI says so.

Everything is scoped to one school at a time; ``today`` is a parameter so the
rules are testable without the wall clock.
"""
import logging
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from academics.models import Parent
from notifications.push import notify_and_push

from .models import FeeReminderLog, FeeReminderSettings, StudentFee

logger = logging.getLogger(__name__)

UNPAID_STATUSES = ('pending', 'partial', 'overdue')
EVENT_TYPE = 'fee_reminder'
CHANNELS = ('in_app', 'sms', 'email')


class _Defaults:
    """Used when a school has no FeeReminderSettings row: everything off."""
    enabled = False
    days_before_due = [3, 0]
    overdue_every_days = 7
    max_overdue_reminders = 4
    send_sms = False
    send_email = False


def get_settings(organization):
    """The school's settings row, or an in-memory default (disabled) if none."""
    row = FeeReminderSettings.all_objects.filter(organization=organization).first()
    return row or _Defaults()


def stage_for(fee_due_date, today, cfg, sent_stages=()):
    """
    The stage to send for a fee due on ``fee_due_date``, or None.
    ``sent_stages`` are stages already delivered (so catch-up never repeats).
    """
    delta = (fee_due_date - today).days
    if delta >= 0:
        offsets = sorted({int(n) for n in (cfg.days_before_due or []) if int(n) >= 0})
        eligible = [n for n in offsets if n >= delta]
        if not eligible:
            return None
        n = eligible[0]
        stage = 'due_today' if n == 0 else f'before_{n}'
        return None if stage in sent_stages else stage
    overdue = -delta
    every = max(1, int(cfg.overdue_every_days))
    k = min(overdue // every, int(cfg.max_overdue_reminders))
    if k < 1:
        return None
    stage = f'overdue_{k * every}'
    return None if stage in sent_stages else stage


def amount_due_on(fee, today):
    """Outstanding amount incl. late fee as of ``today`` (late_fee_as_of is THE helper)."""
    return max(Decimal('0.00'), fee.final_amount + fee.late_fee_as_of(today) - fee.paid_amount)


def build_message(fee, today):
    """(title, body, data) for a fee reminder."""
    student = fee.student
    name = getattr(student, 'full_name', None) or str(student)
    fee_name = fee.fee_structure.fee_type.name
    late = fee.late_fee_as_of(today)
    due = amount_due_on(fee, today)
    amount = f'Rs {due:,.2f}'
    if late > 0:
        amount += f' (includes late fee Rs {late:,.2f})'
    delta = (fee.due_date - today).days
    if delta > 0:
        when = f'is due on {fee.due_date:%d %b %Y} ({delta} day{"s" if delta != 1 else ""} left)'
    elif delta == 0:
        when = f'is due today ({fee.due_date:%d %b %Y})'
    else:
        when = f'was due on {fee.due_date:%d %b %Y} ({-delta} day{"s" if delta != -1 else ""} overdue)'
    title = f'Fee reminder: {fee_name}'
    body = (f'{name}: {fee_name} of {amount} {when}. '
            'Pay from the Fees section of the Kaksha app, or at the school fee office. '
            'Ignore this message if you have already paid.')
    data = {'student_fee_id': str(fee.pk), 'student_id': str(fee.student_id),
            'amount_due': str(due), 'action_url': '/parent/fees'}
    return title, body, data


def candidate_fees(organization, fee_ids=None):
    qs = (StudentFee.objects
          .filter(student__organization=organization, status__in=UNPAID_STATUSES)
          .select_related('student', 'fee_structure__fee_type'))
    if fee_ids is not None:
        qs = qs.filter(pk__in=list(fee_ids))
    return qs


def _contacts(organization, student):
    """(parent user ids, phones, emails) for the student's active parents in this school."""
    parents = list(Parent.all_objects.filter(
        organization=organization, students=student, is_active=True).distinct())
    user_ids = [p.user_profile.user_id for p in parents if p.user_profile_id]
    phones = list(dict.fromkeys(p.phone for p in parents if p.phone))
    emails = list(dict.fromkeys(p.email for p in parents if p.email))
    return user_ids, phones, emails


def _claim(organization, fee, stage, channel):
    """
    The log row to fill in, or None if that channel already succeeded.
    A previously FAILED row is reused so the next run retries it.
    """
    try:
        with transaction.atomic():
            log, created = FeeReminderLog.all_objects.get_or_create(
                student_fee=fee, stage=stage, channel=channel,
                defaults={'organization': organization})
    except IntegrityError:  # concurrent run won the race
        return None
    if not created and log.success:
        return None
    return log


def _finish(log, success, error='', recipients=0):
    log.success, log.error, log.recipients = success, error[:1000], recipients
    log.sent_at = timezone.now()
    log.save(update_fields=['success', 'error', 'recipients', 'sent_at'])


def _record_sms(organization, phone, message):
    from communications.models import SMSLog
    # No SMS provider is connected: record only (same as communications send_bulk).
    SMSLog.objects.create(organization=organization, recipient_phone=phone, message=message[:1000],
                          template_used='fee_reminder', status='sent', sent_at=timezone.now(),
                          provider_response='recorded only; no SMS provider connected')


def _record_email(organization, address, subject, body):
    from communications.models import EmailLog
    # No email provider is connected: record only.
    EmailLog.objects.create(organization=organization, recipient_email=address, subject=subject[:255],
                            body=body, template_used='fee_reminder', status='sent',
                            sent_at=timezone.now(),
                            provider_response='recorded only; no email provider connected')


def _wanted_channels(cfg, user_ids, phones, emails):
    wanted = []
    if user_ids:
        wanted.append('in_app')
    if cfg.send_sms and phones:
        wanted.append('sms')
    if cfg.send_email and emails:
        wanted.append('email')
    return wanted


def run_reminders(organization, today=None, dry_run=False, fee_ids=None):
    """
    Send (or, with dry_run, only count) the reminders due ``today`` for one school.

    Returns {'enabled', 'qualifying', 'sent', 'skipped', 'failed', 'dry_run'}:
    ``qualifying`` fees have a stage to send and someone to send it to; ``sent``
    and ``failed`` count fees; ``skipped`` are fees with no stage due, no
    contact, or already reminded. A disabled school sends nothing.
    """
    today = today or timezone.localdate()
    cfg = get_settings(organization)
    result = {'enabled': bool(cfg.enabled), 'dry_run': dry_run,
              'qualifying': 0, 'sent': 0, 'skipped': 0, 'failed': 0}
    if not cfg.enabled:
        return result

    for fee in candidate_fees(organization, fee_ids):
        try:
            outcome = _process_fee(organization, cfg, fee, today, dry_run)
        except Exception:  # one bad fee must never stop the run
            logger.exception('fee reminder failed for fee %s', fee.pk)
            outcome = 'failed'
        if outcome in ('would_send', 'sent'):
            result['qualifying'] += 1
            if outcome == 'sent':
                result['sent'] += 1
        elif outcome == 'failed':
            result['qualifying'] += 1
            result['failed'] += 1
        else:
            result['skipped'] += 1
    return result


def _process_fee_hub(organization, cfg, fee, today, dry_run):
    """Same stages and FeeReminderLog idempotency as the legacy path, but the message goes
    through the notification hub (ladder: in-app, push, WhatsApp, SMS fallback, ...). The old
    send_sms flag switches SMS on/off in the ladder; email is still only recorded."""
    from notifications.hub import publish
    done = set(FeeReminderLog.all_objects.filter(
        student_fee=fee, success=True, channel='in_app').values_list('stage', flat=True))
    stage = stage_for(fee.due_date, today, cfg, done)
    if stage is None:
        return 'skipped'
    if dry_run:
        return 'would_send'
    log = _claim(organization, fee, stage, 'in_app')
    if log is None:
        return 'skipped'
    title, body, data = build_message(fee, today)
    delta = (fee.due_date - today).days
    payload = {'amount': f'{amount_due_on(fee, today):,.2f}', 'due_date': fee.due_date.isoformat(),
               'stage': stage, 'student_fee_id': str(fee.pk),
               'inapp': {'title': title, 'body': body, 'event_type': EVENT_TYPE, 'related_model': 'StudentFee',
                         'related_object_id': str(fee.pk), 'data': data}}
    if delta < 0:
        payload['days_overdue'] = -delta
    try:
        event = publish('fee_overdue' if delta < 0 else 'fee_due_soon', student=fee.student, payload=payload,
                        organization=organization, subject_key=f'{fee.pk}:{stage}', source='fee_reminder',
                        channel_overrides={'sms': bool(cfg.send_sms)})
    except Exception as exc:
        logger.exception('hub publish failed for fee %s', fee.pk)
        _finish(log, False, error=str(exc))
        return 'failed'
    count = event.deliveries.count() if event is not None else 0
    if count == 0:
        _finish(log, False, error='the hub had nobody to notify')
        return 'skipped'
    _finish(log, True, recipients=count)
    if cfg.send_email:
        _, _, emails = _contacts(organization, fee.student)
        elog = _claim(organization, fee, stage, 'email') if emails else None
        if elog is not None:
            try:
                for address in emails:
                    _record_email(organization, address, title, body)
                _finish(elog, True, recipients=len(emails))
            except Exception as exc:
                _finish(elog, False, error=str(exc))
    return 'sent'


def _process_fee(organization, cfg, fee, today, dry_run):
    if amount_due_on(fee, today) <= 0:
        return 'skipped'
    from notifications.hub import hub_enabled
    if hub_enabled(organization):
        return _process_fee_hub(organization, cfg, fee, today, dry_run)
    user_ids, phones, emails = _contacts(organization, fee.student)
    channels = _wanted_channels(cfg, user_ids, phones, emails)
    if not channels:
        return 'skipped'
    done = {}
    for stage_, channel_ in FeeReminderLog.all_objects.filter(
            student_fee=fee, success=True).values_list('stage', 'channel'):
        done.setdefault(stage_, set()).add(channel_)
    # A stage is finished once every channel wanted now has succeeded for it.
    delivered = {s for s, got in done.items() if set(channels) <= got}
    stage = stage_for(fee.due_date, today, cfg, delivered)
    if stage is None:
        return 'skipped'
    if dry_run:
        return 'would_send'

    title, body, data = build_message(fee, today)
    sent_any = failed_any = False
    for channel in channels:
        log = _claim(organization, fee, stage, channel)
        if log is None:
            continue
        try:
            if channel == 'in_app':
                n = notify_and_push(user_ids, organization, title, body, event_type=EVENT_TYPE,
                                    related_model='StudentFee', related_object_id=fee.pk, data=data)
                if n == 0:
                    raise RuntimeError('no notification was created for the parents')
                _finish(log, True, recipients=n)
            elif channel == 'sms':
                for phone in phones:
                    _record_sms(organization, phone, f'{title}. {body}')
                _finish(log, True, recipients=len(phones))
            else:
                for address in emails:
                    _record_email(organization, address, title, body)
                _finish(log, True, recipients=len(emails))
            sent_any = True
        except Exception as exc:
            logger.exception('fee reminder %s/%s failed for fee %s', stage, channel, fee.pk)
            _finish(log, False, error=str(exc))
            failed_any = True
    if sent_any:
        return 'sent'
    return 'failed' if failed_any else 'skipped'


def run_all(today=None, dry_run=False, org_slug=None):
    """Run for every school with reminders enabled (or one school by slug)."""
    from tenants.models import Organization
    orgs = Organization.objects.all()
    if org_slug:
        orgs = orgs.filter(slug=org_slug)
    out = {}
    for org in orgs:
        try:
            out[org.slug] = run_reminders(org, today=today, dry_run=dry_run)
        except Exception:
            logger.exception('fee reminders failed for school %s', org.slug)
            out[org.slug] = {'error': True}
    return out
