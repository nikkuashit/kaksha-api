"""
The hub engine: publish -> deliveries -> worker (consent, hours, caps, adapters) -> escalation.

State machine in one paragraph. ``create_event`` snapshots the ladder on the event and issues
step 0: one NotificationDelivery per (recipient, channel). The worker (``run_once``, cron every
minute) sends due deliveries. A delivery that settles (sent/failed/skipped) is "armed" with
``escalate_after``. When every delivery of a lineage (event, recipient, ladder_step, attempt)
has settled and the latest ``escalate_after`` has passed, ``advance`` decides: acknowledged
-> stop; the step's goal met (delivered, or acknowledged for require_ack steps) -> stop;
otherwise repeat the step (``repeat``) or issue the next step. A call-task step creates a
CallTask, which escalates to the next step the same way. Idempotency: ``escalated_at`` is set
by compare-and-set, and a step is never issued twice for the same recipient and attempt.
At-least-once sending: a crash between the provider call and the commit can re-send once; the
delivery id is the idempotency key adapters should pass to providers.
"""
import logging
import os
import socket
from datetime import timedelta, timezone as dt_tz
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from tenants.audit import record_audit

from ..models_hub import (
    EXTERNAL_CHANNELS, CallTask, HubSettings, NotificationDelivery, NotificationEvent, WorkerLock, record_usage,
)
from . import clock, hours as hours_mod, policy as policy_mod, recipients as rec_mod, render, tokens
from .adapters import SendResult, get_adapter, mask_contact, provider_name
from .catalog import CALL_TASK, check_payload, get_spec, ladder_for

logger = logging.getLogger('kaksha.notify')

SETTLED_OK = ('delivered', 'read', 'acknowledged')
# Skip reasons for which repeating a step is pointless (the guardian simply cannot be reached that way).
UNREACHABLE = {'no_consent', 'no_contact', 'calls_not_allowed', 'recipient_ended', 'opted_out'}
ESCALATING_SKIPS = UNREACHABLE | {'no_school_hours'}
MAX_SEND_ATTEMPTS = 3
LOCK_TTL = 300


# ------------------------------------------------------------------ switches


def hub_settings(organization):
    return HubSettings.all_objects.filter(organization=organization).first() if organization else None


def _feature_available(organization):
    try:
        from tenants.features import FEATURE_KEYS, organization_has_feature
        return organization_has_feature(organization, 'notifications') if 'notifications' in FEATURE_KEYS else True
    except Exception:
        return True


def hub_enabled(organization):
    cfg = hub_settings(organization)
    return bool(cfg and cfg.enabled and _feature_available(organization))


def _audit(delivery_or_event, org, action, **extra):
    """One audit row per state change. Only ids, channel, status and codes: never contacts or text."""
    obj = ('notifications.' + delivery_or_event.__class__.__name__, str(delivery_or_event.pk), '')
    record_audit(None, org, f'notify_{action}', obj, extra=extra)


# ------------------------------------------------------------------ publishing


def _apply_overrides(ladder, overrides, calls_allowed):
    steps = []
    for step in ladder:
        step = dict(step)
        chans = list(step['channels'])
        if overrides.get('sms') is False:
            chans = [c for c in chans if c != 'sms']
        if not calls_allowed:
            chans = [c for c in chans if c != 'voice']
        if chans:
            step['channels'] = chans
            steps.append(step)
    if overrides.get('sms') is True and not any('sms' in s['channels'] for s in steps):
        at = next((i for i, s in enumerate(steps) if CALL_TASK in s['channels']), len(steps))
        steps.insert(at, {'channels': ['sms'], 'wait_seconds': 0, 'require_ack': False})
    return steps


def create_event(event_type, student=None, payload=None, organization=None, subject_key=None, source='',
                 channel_overrides=None):
    spec = get_spec(event_type)
    payload = check_payload(spec, payload)
    org = organization or getattr(student, 'organization', None)
    if org is None:
        return None
    if student is not None and student.organization_id != org.id:
        raise ValueError('student belongs to a different school')
    if spec.needs_student and student is None:
        raise ValueError(f'{event_type} needs a student')
    cfg = hub_settings(org)
    if not (cfg and cfg.enabled and _feature_available(org)):
        return None
    eff = policy_mod.effective(org, event_type)
    severity = policy_mod.resolve_severity(spec, payload, eff)
    if not eff['enabled'] and severity < 5:
        return None
    if subject_key is None:
        subject_key = spec.default_subject_key(payload)
    now = clock.now()
    window_start = now - timedelta(hours=spec.dedupe_hours)
    dup = NotificationEvent.all_objects.filter(
        organization=org, event_type=event_type, student=student, subject_key=subject_key,
        created_at__gte=window_start, deliveries__isnull=False).order_by('-created_at').first()
    if dup is not None:
        return dup
    ladder = _apply_overrides(ladder_for(spec, severity, eff['ladder']), channel_overrides or {},
                              eff['calls_allowed'] or severity >= 5)
    with transaction.atomic():
        event = NotificationEvent.all_objects.create(
            organization=org, event_type=event_type, severity=severity, student=student,
            subject_key=subject_key[:120], payload=payload, source=source[:50], ladder=ladder)
        # created_at follows the (injectable) clock so dedupe windows are testable; in production now == real now
        NotificationEvent.all_objects.filter(pk=event.pk).update(created_at=now)
        event.created_at = now
        issue_step(event, 0, 1, now)
    _audit(event, org, 'event', event_type=event_type, severity=severity, source=source[:50],
           deliveries=event.deliveries.count())
    _process_inline(event, now)
    return event


def _process_inline(event, now):
    """In-app rows are cheap DB writes: create them now so the inbox is up to date immediately."""
    try:
        for d in event.deliveries.filter(channel='in_app', status='queued', scheduled_for__lte=now):
            process_delivery(d, now, _Ctx())
    except Exception:
        logger.exception('inline in-app delivery failed for event %s', event.pk)


def _event_recipients(event, spec):
    """Recipients of an event, honouring the audience."""
    org = event.organization
    if spec.audience.startswith('staff:'):
        out = []
        for u in rec_mod.staff_for_role(org, spec.audience.split(':', 1)[1], event.student):
            out.append(rec_mod.Recipient(user=u, has_portal=True, name=u.get_username()))
        return out
    return rec_mod.resolve_guardians(event.student, event.severity)


def _is_duplicate(event, rec, channel, spec, now):
    """Per-recipient dedupe against OTHER events: (event_type, student, subject_key, recipient, channel)."""
    qs = NotificationDelivery.all_objects.filter(
        organization=event.organization, event__event_type=event.event_type, event__student=event.student,
        event__subject_key=event.subject_key, channel=channel,
        event__created_at__gte=now - timedelta(hours=spec.dedupe_hours),
    ).exclude(event=event).exclude(status__in=('failed', 'skipped'))
    if rec.guardian is not None:
        qs = qs.filter(guardian=rec.guardian)
    else:
        qs = qs.filter(recipient=rec.user)
    return qs.exists()


def issue_step(event, index, attempt, now, from_delivery=None, only_key=None, only_channels=None):
    """Create the deliveries (or call task) of ladder step ``index``. Idempotent per recipient/attempt."""
    spec = get_spec(event.event_type)
    step = event.ladder[index]
    if CALL_TASK in step['channels']:
        return _issue_call_task(event, index, step, now, from_delivery)
    cfg = hub_settings(event.organization)
    created = []
    for rec in _event_recipients(event, spec):
        if only_key is not None and rec.key != only_key:
            continue
        if NotificationDelivery.all_objects.filter(
                event=event, ladder_step=index, attempt=attempt,
                **({'guardian': rec.guardian} if rec.guardian is not None else {'recipient': rec.user})).exists():
            continue
        tweak = spec.recipient_filter(event, rec) if spec.recipient_filter else None
        if tweak and tweak.get('skip'):
            continue
        drop = set((tweak or {}).get('drop_channels') or ())
        pref = rec_mod.get_preference(rec.guardian, rec.user)
        if pref and pref.preferred_channels and event.severity <= 3:
            drop |= {c for c in step['channels'] if c in EXTERNAL_CHANNELS and c not in pref.preferred_channels}
        language = rec_mod.language_for(cfg, event.organization, rec.guardian, rec.user)
        for channel in step['channels']:
            if only_channels is not None and channel not in only_channels:
                continue
            if channel in drop or channel not in spec.templates:
                continue
            status, err = 'queued', ''
            if channel in ('in_app', 'push'):
                if rec.user is None or not rec.has_portal:
                    continue
            else:
                if not rec.external_ok:
                    continue
                if not rec.phone:
                    status, err = 'skipped', 'no_contact'
            if _is_duplicate(event, rec, channel, spec, now):
                continue
            created.append(NotificationDelivery.all_objects.create(
                organization=event.organization, event=event, recipient=rec.user, guardian=rec.guardian,
                contact_masked=mask_contact(rec.phone if channel in EXTERNAL_CHANNELS else ''),
                channel=channel, language=language, template_key=spec.templates[channel], status=status,
                error_code=err, scheduled_for=now, attempt=attempt, ladder_step=index,
                escalated_from=from_delivery))
    for d in created:
        if d.status == 'skipped':
            _arm(d, event, now, immediate=True)
            d.save(update_fields=['escalate_after'])
            _audit(d, event.organization, 'skipped', channel=d.channel, error_code=d.error_code, step=index)
    return created


# ------------------------------------------------------------------ call tasks


def _issue_call_task(event, index, step, now, from_delivery):
    if CallTask.all_objects.filter(event=event, ladder_step=index).exists():
        return []
    spec = get_spec(event.event_type)
    org = event.organization
    role = step.get('assign_role') or spec.task_role
    staff = rec_mod.staff_for_role(org, role, event.student)
    reason = f'{spec.label}: guardian not reached'
    if role == 'class_teacher' and not staff:
        role = 'principal'
        staff = rec_mod.staff_for_role(org, role, event.student)
        reason += ' (no class teacher assigned)'
    contacts = [{'name': r.name, 'phone': r.phone, 'relation': r.relation}
                for r in rec_mod.resolve_guardians(event.student, 5 if event.severity >= 5 else event.severity)
                if r.phone][:5]
    main = contacts[0] if contacts else {'name': '', 'phone': ''}
    assignee = staff[0] if role == 'class_teacher' and staff else None
    wait = int(step.get('wait_seconds') or 0)
    has_next = index + 1 < len(event.ladder)
    task = CallTask.all_objects.create(
        organization=org, student=event.student, event=event, delivery=from_delivery, assigned_to=assignee,
        assigned_role=role, reason=reason[:255], guardian_name=main['name'][:200], guardian_phone=main['phone'][:20],
        contacts=contacts, due_at=now + timedelta(seconds=wait or 3600), ladder_step=index,
        escalate_after=(now + timedelta(seconds=wait)) if has_next else None)
    _audit(task, org, 'call_task_created', role=role, step=index, event_type=event.event_type)
    _notify_staff(org, assignee and [assignee] or staff[:10], event)
    return [task]


def _notify_staff(org, users, event):
    from ..models import Notification
    child = getattr(event.student, 'first_name', '') or 'a student'
    for u in users:
        try:
            Notification.objects.create(
                user=u, title='Follow-up call needed', channel='in_app', event_type='call_task',
                body=f'Please call the guardian of {child} (see Call tasks).', priority='high', status='sent',
                sent_at=timezone.now(), related_model='notifications.NotificationEvent',
                related_object_id=event.id, metadata={'event_id': str(event.id)})
        except Exception:
            logger.exception('could not notify staff about call task')


def advance_task(task, now, any_status=False):
    """A call task nobody resolved in time (or whose caller could not reach the guardian)
    escalates to the next ladder step."""
    qs = CallTask.all_objects.filter(pk=task.pk, escalated_at__isnull=True)
    if not any_status:
        qs = qs.filter(status__in=('open', 'in_progress'))
    updated = qs.update(escalated_at=now)
    if not updated:
        return
    event = task.event
    _refresh_ack(event)
    if event.acknowledged_at:
        return
    if task.ladder_step + 1 < len(event.ladder):
        issue_step(event, task.ladder_step + 1, 1, now)


# ------------------------------------------------------------------ acknowledgement


def _refresh_ack(event, now=None):
    """Opening the in-app notice counts as acknowledging (plan 3.2)."""
    event.refresh_from_db(fields=['acknowledged_at', 'acknowledged_via'])
    if event.acknowledged_at or event.severity < 2:
        return
    from ..models import Notification
    if Notification.objects.filter(metadata__event_id=str(event.id), read_at__isnull=False).exists():
        acknowledge_event(event, 'app_open', now=now)
        event.refresh_from_db(fields=['acknowledged_at', 'acknowledged_via'])


def acknowledge_event(event, via, by_user=None, delivery=None, now=None):
    """Stop everything for this event. True when this call did the acknowledging."""
    now = now or clock.now()
    won = NotificationEvent.all_objects.filter(pk=event.pk, acknowledged_at__isnull=True).update(
        acknowledged_at=now, acknowledged_via=via[:20])
    if not won:
        return False
    org = event.organization
    NotificationDelivery.all_objects.filter(event=event, status__in=NotificationDelivery.PENDING).update(
        status='skipped', error_code='acknowledged', updated_at=now)
    NotificationDelivery.all_objects.filter(event=event, acknowledged_at__isnull=True).update(acknowledged_at=now)
    if delivery is not None:
        NotificationDelivery.all_objects.filter(pk=delivery.pk).update(status='acknowledged')
    cancelled = CallTask.all_objects.filter(event=event, status__in=('open', 'in_progress')).update(
        status='cancelled', updated_at=now)
    event.acknowledged_at, event.acknowledged_via = now, via[:20]
    _audit(event, org, 'acknowledged', via=via, by=getattr(by_user, 'pk', None), cancelled_tasks=cancelled)
    return True


# ------------------------------------------------------------------ worker


class _Ctx:
    """Per-run caches so a batch does not re-read the same settings for every delivery."""

    def __init__(self):
        self.cfg, self.hours, self.policy = {}, {}, {}

    def get_cfg(self, org):
        if org.pk not in self.cfg:
            self.cfg[org.pk] = hub_settings(org)
        return self.cfg[org.pk]

    def get_hours(self, org):
        if org.pk not in self.hours:
            self.hours[org.pk] = hours_mod.get_hours(org)
        return self.hours[org.pk]

    def get_policy(self, org, event_type):
        k = (org.pk, event_type)
        if k not in self.policy:
            self.policy[k] = policy_mod.effective(org, event_type)
        return self.policy[k]


def _hold(d, until, code, now):
    d.status, d.scheduled_for, d.error_code = 'held', until, code
    d.save(update_fields=['status', 'scheduled_for', 'error_code', 'updated_at'])
    _audit(d, d.organization, 'held', channel=d.channel, reason=code, until=until.isoformat())


def _skip(d, code, now, event):
    d.status, d.error_code = 'skipped', code
    if d.channel in EXTERNAL_CHANNELS and code in ESCALATING_SKIPS:
        _arm(d, event, now, immediate=True)
    d.save(update_fields=['status', 'error_code', 'escalate_after', 'updated_at'])
    _audit(d, d.organization, 'skipped', channel=d.channel, error_code=code)


def _arm(d, event, now, immediate=False):
    """Set escalate_after when a later action (repeat/next step) exists and this channel matters."""
    ladder = event.ladder
    if d.ladder_step >= len(ladder):
        return
    step = ladder[d.ladder_step]
    more = d.ladder_step + 1 < len(ladder) or d.attempt < int(step.get('repeat') or 1)
    if not more or not (d.channel in EXTERNAL_CHANNELS or step.get('require_ack')):
        return
    d.escalate_after = now if immediate else now + timedelta(seconds=int(step.get('wait_seconds') or 0))


def _revalidate(d, event):
    """Reason code if the recipient must no longer be contacted, else None. Re-checked at send time:
    a link can end or a student can be deleted between publishing and sending."""
    org_id = event.organization_id
    if d.guardian_id:
        g = d.guardian
        if g.deleted_at is not None or not g.is_active or g.organization_id != org_id:
            return 'recipient_ended'
        if event.student_id:
            from academics.models import StudentParent
            from academics.models_safety import relationship_active_q
            st = event.student
            if st.deleted_at is not None or st.organization_id != org_id:
                return 'recipient_ended'
            if not StudentParent.objects.filter(relationship_active_q(), student=st, parent=g).exists():
                return 'recipient_ended'
    if d.recipient_id:
        u = d.recipient
        profile = getattr(u, 'profile', None)
        if not u.is_active or profile is None or profile.organization_id != org_id:
            return 'recipient_ended'
    return None


def _needs_approval(channel):
    """True when the configured provider only sends templates approved in MessageTemplateMap."""
    if channel not in EXTERNAL_CHANNELS:
        return False
    try:
        return bool(getattr(get_adapter(channel), 'requires_approved_template', False))
    except Exception:
        return False


def _contact_for(d):
    if d.channel in ('whatsapp', 'sms', 'voice') and d.guardian_id:
        g = d.guardian
        return (g.phone or g.alternate_phone or '').strip()
    return ''


def _cap_state(d, event, cfg, hours, now):
    """(blocked_until, code) when a cap blocks this send; (None, '') otherwise."""
    org = event.organization
    daily = (cfg.daily_cap_per_channel or {}).get(d.channel)
    if daily:
        sent_today = NotificationDelivery.all_objects.filter(
            organization=org, channel=d.channel, sent_at__gte=hours_mod.start_of_local_day(hours, now)).count()
        if sent_today >= int(daily):
            return hours_mod.start_of_next_local_day(hours, now), 'cap_daily'
    if cfg.monthly_cost_cap is not None and d.channel in EXTERNAL_CHANNELS:
        spent = NotificationDelivery.all_objects.filter(
            organization=org, sent_at__gte=hours_mod.start_of_local_month(hours, now)
        ).aggregate(t=Sum('cost_estimate'))['t'] or Decimal('0')
        if spent >= cfg.monthly_cost_cap:
            return hours_mod.start_of_next_local_month(hours, now), 'cap_monthly'
    return None, ''


def _alert_admins(org, key, title, body):
    from accounts.models import UserProfile
    from ..models import Notification
    if Notification.objects.filter(event_type='notification_usage', metadata__alert_key=key).exists():
        return
    for p in UserProfile.objects.filter(organization=org, role='school_admin', user__is_active=True):
        Notification.objects.create(
            user=p.user, title=title, body=body, channel='in_app', event_type='notification_usage',
            status='sent', sent_at=timezone.now(), priority='high', metadata={'alert_key': key})


def _usage_alerts(d, cfg, hours, now):
    """Warn the school's admins when a channel passes the alert threshold of its daily cap."""
    daily = (cfg.daily_cap_per_channel or {}).get(d.channel)
    if not daily:
        return
    used = NotificationDelivery.all_objects.filter(
        organization=d.organization, channel=d.channel,
        sent_at__gte=hours_mod.start_of_local_day(hours, now)).count()
    day = hours_mod.local(hours, now).date().isoformat()
    if used >= int(daily):
        _alert_admins(d.organization, f'{d.organization_id}:{d.channel}:{day}:cap',
                      'Daily notification limit reached',
                      f'The daily {d.channel} limit ({daily}) is reached. Non-critical messages wait until tomorrow.')
    elif used * 100 >= int(daily) * (cfg.alert_threshold_percent or 80):
        _alert_admins(d.organization, f'{d.organization_id}:{d.channel}:{day}:warn',
                      'Notification limit almost reached',
                      f'{used} of {daily} daily {d.channel} messages used.')


def process_delivery(d, now, ctx):
    """Send (or hold, skip, retry) one due delivery. Never raises."""
    try:
        return _process_delivery(d, now, ctx)
    except Exception:
        logger.exception('delivery %s crashed', d.pk)
        return None


def _process_delivery(d, now, ctx):
    d = NotificationDelivery.all_objects.select_related(
        'event', 'event__student', 'event__organization', 'guardian', 'recipient', 'organization').get(pk=d.pk)
    if d.status not in NotificationDelivery.PENDING or d.scheduled_for > now:
        return d
    event, org = d.event, d.organization
    cfg = ctx.get_cfg(org)
    if not (cfg and cfg.enabled):
        _skip(d, 'hub_disabled', now, event)
        return d
    if d.organization_id != event.organization_id:
        _skip(d, 'tenant_mismatch', now, event)
        return d
    if event.acknowledged_at:
        _skip(d, 'acknowledged', now, event)
        return d
    reason = _revalidate(d, event)
    if reason:
        _skip(d, reason, now, event)
        return d
    if not rec_mod.consent_allows(cfg, d.guardian, d.channel):
        row_out = d.guardian_id and d.guardian.channel_consents.filter(channel=d.channel, status='opted_out').exists()
        _skip(d, 'opted_out' if row_out else 'no_consent', now, event)
        return d
    pol = ctx.get_policy(org, event.event_type)
    hrs = ctx.get_hours(org)
    sev = event.severity
    if d.channel == 'voice':
        if not pol['calls_allowed'] and sev < 5:
            _skip(d, 'calls_not_allowed', now, event)
            return d
        if not hours_mod.is_open(hrs, now):
            nxt = hours_mod.next_open(hrs, now)
            if nxt is None:
                _skip(d, 'no_school_hours', now, event)
            else:
                _hold(d, nxt, 'outside_school_hours', now)
            return d
    elif d.channel in ('whatsapp', 'sms') and sev < 5:
        if not hours_mod.in_message_window(hrs, now):
            _hold(d, hours_mod.next_window_start(hrs, now), 'outside_message_window', now)
            return d
        pref = rec_mod.get_preference(d.guardian, d.recipient)
        if pref and pref.quiet_start and pref.quiet_end:
            t = hours_mod.local(hrs, now).time()
            qs, qe = pref.quiet_start, pref.quiet_end
            quiet = (qs <= t < qe) if qs <= qe else (t >= qs or t < qe)
            if quiet:
                loc = hours_mod.local(hrs, now)
                until = loc.replace(hour=qe.hour, minute=qe.minute, second=0, microsecond=0)
                if until <= loc:
                    until += timedelta(days=1)
                _hold(d, until.astimezone(dt_tz.utc), 'guardian_quiet_hours', now)
                return d
    blocked_until, code = _cap_state(d, event, cfg, hrs, now)
    if blocked_until is not None:
        if sev < 5:
            _hold(d, blocked_until, code, now)
            _alert_admins(org, f'{org.pk}:{d.channel}:{hours_mod.local(hrs, now).date()}:{code}',
                          'Notification limit reached',
                          f'The {code.replace("cap_", "")} limit for {d.channel} is reached. '
                          'Non-critical messages are on hold; critical alerts still go out.')
            return d
        logger.warning('hub cap exceeded for critical event %s (sent anyway)', event.pk)
    # render
    school = org.name
    child = getattr(event.student, 'first_name', '') or ''
    step = event.ladder[d.ladder_step] if d.ladder_step < len(event.ladder) else {}
    ack = ''
    if step.get('require_ack') and d.channel in EXTERNAL_CHANNELS:
        ack = tokens.ack_url(tokens.make_token(d.id, now))
    try:
        rendered = render.render(event, d.channel, d.language, school, child, ack,
                                 enforce_approval=_needs_approval(d.channel))
    except render.RenderError as exc:
        code = 'template_not_approved' if isinstance(exc, render.TemplateNotApproved) else 'render_error'
        d.status, d.error_code = 'failed', code
        _arm(d, event, now, immediate=True)     # the next ladder step (another channel) goes out now
        d.save(update_fields=['status', 'error_code', 'escalate_after', 'updated_at'])
        _audit(d, org, 'failed', channel=d.channel, error_code=code)
        logger.warning('render failed for delivery %s (%s): %s', d.pk, code, exc)
        return d
    try:
        adapter = get_adapter(d.channel)
        result = adapter.send(d, rendered, _contact_for(d))
        cost = adapter.estimate_cost(d.channel, rendered)
        pname = adapter.name
    except Exception:
        logger.exception('adapter crashed for delivery %s', d.pk)
        result, cost, pname = SendResult(False, error_code='adapter_exception', retriable=True), Decimal('0'), \
            provider_name()
    d.provider = pname[:30]
    d.template_key = rendered.template_key
    d.language = rendered.language
    d.send_attempts += 1
    if result.skipped:
        d.status, d.error_code = 'skipped', (result.error_code or 'skipped')[:40]
        d.save(update_fields=['status', 'error_code', 'provider', 'language', 'send_attempts', 'updated_at'])
        _audit(d, org, 'skipped', channel=d.channel, error_code=d.error_code)
        return d
    if result.ok:
        d.status = 'delivered' if result.delivered else 'sent'
        d.sent_at = now
        d.delivered_at = now if result.delivered else None
        d.provider_message_id = (result.provider_id or '')[:120]
        d.cost_estimate = cost
        d.error_code = ''
        d.usage_units = 1       # voice: one minute booked now (an attempted call is at least a minute); see meter_voice
        _arm(d, event, now)
        d.save()
        record_usage(org, d.channel, event.event_type, cost, when=now, tz_name=hrs.timezone)
        _audit(d, org, d.status, channel=d.channel, provider=d.provider, severity=sev, step=d.ladder_step,
               attempt=d.attempt)
        _usage_alerts(d, cfg, hrs, now)
        return d
    d.error_code = (result.error_code or 'send_failed')[:40]
    if result.retriable and d.send_attempts < MAX_SEND_ATTEMPTS:
        d.status = 'queued'
        d.scheduled_for = now + timedelta(seconds=60 * 2 ** (d.send_attempts - 1))
        d.save()
        _audit(d, org, 'retry', channel=d.channel, error_code=d.error_code, send_attempts=d.send_attempts)
        return d
    d.status = 'failed'
    _arm(d, event, now, immediate=True)
    d.save()
    _audit(d, org, 'failed', channel=d.channel, provider=d.provider, error_code=d.error_code)
    return d


# ------------------------------------------------------------------ escalation


def _lineage(d):
    base = NotificationDelivery.all_objects.filter(event=d.event_id, ladder_step=d.ladder_step, attempt=d.attempt)
    if d.guardian_id:
        return base.filter(guardian_id=d.guardian_id)
    return base.filter(recipient_id=d.recipient_id)


def advance(d, now):
    """Decide what follows a settled delivery. Returns 'waiting', 'done' or 'escalated'."""
    d = NotificationDelivery.all_objects.select_related('event', 'event__organization', 'event__student').get(pk=d.pk)
    if d.escalated_at:
        return 'done'
    lineage = list(_lineage(d))
    if any(x.status in NotificationDelivery.PENDING for x in lineage):
        return 'waiting'
    due = max((x.escalate_after for x in lineage if x.escalate_after), default=None)
    if due and due > now:
        return 'waiting'
    if not NotificationDelivery.all_objects.filter(pk=d.pk, escalated_at__isnull=True).update(escalated_at=now):
        return 'done'
    _lineage(d).filter(escalated_at__isnull=True).update(escalated_at=now)
    event = d.event
    _refresh_ack(event, now)
    if event.acknowledged_at:
        return 'done'
    step = event.ladder[d.ladder_step]
    if not step.get('require_ack'):
        external = [x for x in lineage if x.channel in EXTERNAL_CHANNELS]
        if not external or any(x.status in SETTLED_OK for x in external):
            return 'done'
    key = d.recipient_key
    unreachable = any(x.error_code in UNREACHABLE for x in lineage if x.status == 'skipped')
    if d.attempt < int(step.get('repeat') or 1) and not unreachable:
        only = {'voice'} if 'voice' in step['channels'] else None
        issue_step(event, d.ladder_step, d.attempt + 1, now, d, only_key=key, only_channels=only)
        _audit(d, event.organization, 'repeat', step=d.ladder_step, attempt=d.attempt + 1)
        return 'escalated'
    if d.ladder_step + 1 < len(event.ladder):
        issue_step(event, d.ladder_step + 1, 1, now, d, only_key=key)
        _audit(d, event.organization, 'escalate', from_step=d.ladder_step, to_step=d.ladder_step + 1)
        return 'escalated'
    _audit(d, event.organization, 'ladder_exhausted', step=d.ladder_step)
    return 'done'


# ------------------------------------------------------------------ status webhooks


_RANK = {'queued': 0, 'sent': 1, 'delivered': 2, 'read': 3, 'acknowledged': 4}
CALLBACK_REASON = 'Guardian asked to talk to the school (pressed 2 on the call)'


def voice_minutes(seconds):
    """Whole minutes billed for a call: ceil(seconds / 60), at least 1 (an attempted or answered call)."""
    return max(1, -(-int(seconds or 0) // 60))


def meter_voice(d, seconds, now):
    """Voice usage is in MINUTES. ``send`` books one minute (the minimum for an attempted call); the receipt's
    talk time trues it up. Idempotent: a repeated receipt books nothing (compare-and-set on usage_units)."""
    minutes = voice_minutes(seconds)
    booked = d.usage_units
    extra = minutes - booked
    if extra <= 0:
        return False
    try:
        rate = get_adapter('voice').estimate_cost('voice')
    except Exception:
        rate = Decimal('0')
    cost = rate * extra
    won = NotificationDelivery.all_objects.filter(pk=d.pk, usage_units=booked).update(
        usage_units=minutes, cost_estimate=F('cost_estimate') + cost)
    if not won:
        return False
    record_usage(d.organization, 'voice', d.event.event_type, cost, count=extra, when=d.sent_at or now,
                 tz_name=hours_mod.get_hours(d.organization).timezone)
    d.usage_units = minutes
    _audit(d, d.organization, 'voice_metered', minutes=minutes, seconds=int(seconds or 0))
    return True


def _request_callback(d, now):
    """Keypad '2': the guardian wants to talk to the school. Stop the repeats and give staff a call task."""
    event = d.event
    changed = acknowledge_event(event, 'keypad', delivery=d, now=now)
    if CallTask.all_objects.filter(event=event, delivery=d, reason=CALLBACK_REASON).exists():
        return changed
    spec = get_spec(event.event_type)
    org = event.organization
    role = spec.task_role
    staff = rec_mod.staff_for_role(org, role, event.student)
    if role == 'class_teacher' and not staff:
        role = 'principal'
        staff = rec_mod.staff_for_role(org, role, event.student)
    g = d.guardian
    name = f'{g.first_name} {g.last_name}'.strip() if g is not None else ''
    phone = (g.phone or g.alternate_phone or '').strip() if g is not None else ''
    assignee = staff[0] if role == 'class_teacher' and staff else None
    task = CallTask.all_objects.create(
        organization=org, student=event.student, event=event, delivery=d, assigned_to=assignee, assigned_role=role,
        reason=CALLBACK_REASON, guardian_name=name[:200], guardian_phone=phone[:20],
        contacts=[{'name': name, 'phone': phone, 'relation': getattr(g, 'relation', '')}] if phone else [],
        due_at=now + timedelta(hours=1), ladder_step=d.ladder_step)
    _audit(task, org, 'call_task_created', role=role, step=d.ladder_step, event_type=event.event_type,
           via='keypad_2')
    _notify_staff(org, [assignee] if assignee else staff[:10], event)
    return True


def apply_status_update(u, now=None):
    """Apply one provider callback (delivery receipt, call receipt with keypad digit, inbound STOP).
    Returns True if it changed anything. Idempotent: the same receipt twice changes nothing the second time."""
    now = now or clock.now()
    d = None
    if u.provider_id:
        d = NotificationDelivery.all_objects.select_related('event', 'organization', 'guardian').filter(
            provider=u.provider, provider_message_id=u.provider_id).first()
    if u.kind == 'optout':
        return record_optout(u, d, now)
    if d is None:
        return False
    if u.kind == 'ack':
        return acknowledge_event(d.event, 'callback', delivery=d, now=now)
    changed = _apply_status(d, u, now)
    if d.channel == 'voice' and (u.duration_seconds or u.status in ('delivered', 'read')):
        changed |= meter_voice(d, u.duration_seconds, now)
    if u.digit == '1':
        d.refresh_from_db()
        changed |= acknowledge_event(d.event, 'keypad', delivery=d, now=now)
    elif u.digit == '2':
        d.refresh_from_db()
        changed |= _request_callback(d, now)
    return changed


def _apply_status(d, u, now):
    status = u.status
    if status == 'failed':
        if d.status in ('delivered', 'read', 'acknowledged'):
            return False
        if d.status == 'failed' and d.error_code == (u.error_code or 'provider_failed')[:40]:
            return False
        d.status, d.error_code = 'failed', (u.error_code or 'provider_failed')[:40]
        _arm(d, d.event, now, immediate=True)
        d.save()
        _audit(d, d.organization, 'failed', channel=d.channel, error_code=d.error_code, via='webhook')
        return True
    if status in ('delivered', 'read') and _RANK.get(status, 0) > _RANK.get(d.status, 0 if d.status != 'failed' else -1):
        d.status = status
        if status == 'delivered' or not d.delivered_at:
            d.delivered_at = d.delivered_at or now
        if status == 'read':
            d.read_at = now
        d.error_code = ''
        d.save()
        _audit(d, d.organization, status, channel=d.channel, via='webhook')
        return True
    return False


def record_optout(u, d, now):
    """Inbound STOP: opt every guardian record holding this number out (by number, across schools)."""
    from academics.models import Parent
    guardians = []
    if d is not None and d.guardian_id:
        guardians = [d.guardian]
    elif u.phone:
        tail = rec_mod.normalise_phone(u.phone)
        if len(tail) >= 10:
            guardians = list(Parent.all_objects.filter(Q(phone__endswith=tail) | Q(alternate_phone__endswith=tail)))
    channels = [u.channel] if u.channel in EXTERNAL_CHANNELS else list(EXTERNAL_CHANNELS)
    for g in guardians:
        for ch in channels:
            rec_mod.set_consent(g, ch, 'opted_out', 'whatsapp_stop', now)
        NotificationDelivery.all_objects.filter(guardian=g, channel__in=channels,
                                                status__in=NotificationDelivery.PENDING).update(
            status='skipped', error_code='opted_out')
        record_audit(None, g.organization_id, 'notify_optout', ('academics.Parent', str(g.pk), ''),
                     extra={'channels': ','.join(channels)})
    return bool(guardians)


def acknowledge_delivery(delivery, via, by_user=None, now=None):
    return acknowledge_event(delivery.event, via, by_user=by_user, delivery=delivery, now=now)


# ------------------------------------------------------------------ worker loop


def _acquire(now, holder):
    WorkerLock.objects.get_or_create(name='process_notifications')
    won = WorkerLock.objects.filter(name='process_notifications').filter(
        Q(locked_until__isnull=True) | Q(locked_until__lt=now)).update(
        locked_until=now + timedelta(seconds=LOCK_TTL), holder=holder)
    return bool(won)


def _release(holder, now=None):
    WorkerLock.objects.filter(name='process_notifications', holder=holder).update(
        locked_until=None, holder='', last_run_at=now or clock.now())


def run_once(now=None, batch=200, organization=None):
    """One worker pass. Returns counters. Safe to run concurrently (the lock makes the second a no-op)."""
    now = now or clock.now()
    holder = f'{socket.gethostname()}:{os.getpid()}'
    result = {'locked': False, 'processed': 0, 'escalated': 0, 'tasks_escalated': 0, 'delays': 0}
    if not _acquire(now, holder):
        result['locked'] = True
        return result
    try:
        ctx = _Ctx()
        due = NotificationDelivery.all_objects.filter(
            status__in=NotificationDelivery.PENDING, scheduled_for__lte=now)
        if organization is not None:
            due = due.filter(organization=organization)
        for d in due.select_related('event').order_by('-event__severity', 'scheduled_for')[:batch]:
            process_delivery(d, now, ctx)
            result['processed'] += 1
        esc = NotificationDelivery.all_objects.filter(escalate_after__lte=now, escalated_at__isnull=True,
                                                      status__in=NotificationDelivery.SETTLED)
        if organization is not None:
            esc = esc.filter(organization=organization)
        for d in esc.order_by('escalate_after')[:batch]:
            try:
                if advance(d, now) == 'escalated':
                    result['escalated'] += 1
            except Exception:
                logger.exception('escalation failed for delivery %s', d.pk)
        tasks = CallTask.all_objects.filter(escalate_after__lte=now, escalated_at__isnull=True,
                                            status__in=('open', 'in_progress')).select_related('event')
        if organization is not None:
            tasks = tasks.filter(organization=organization)
        for t in tasks[:batch]:
            try:
                advance_task(t, now)
                result['tasks_escalated'] += 1
            except Exception:
                logger.exception('call task escalation failed for %s', t.pk)
        try:
            from .publishers import scan_pickup_delays
            result['delays'] = scan_pickup_delays(now, organization)
        except Exception:
            logger.exception('pickup delay scan failed')
        # Deliveries created by this pass (next steps) that are already due go out now.
        again = NotificationDelivery.all_objects.filter(status='queued', scheduled_for__lte=now)
        if organization is not None:
            again = again.filter(organization=organization)
        for d in again.select_related('event').order_by('-event__severity')[:batch]:
            process_delivery(d, now, ctx)
            result['processed'] += 1
    finally:
        _release(holder)
    return result


# ------------------------------------------------------------------ test send


def send_test_message(organization, user, channel, now=None):
    """Send a fixed test message to the admin's own phone. Counts toward usage, never toward caps."""
    from types import SimpleNamespace
    import uuid
    now = now or clock.now()
    phone = (getattr(getattr(user, 'profile', None), 'phone', '') or '').strip()
    if not phone:
        return {'ok': False, 'error': 'no_phone'}
    if channel not in EXTERNAL_CHANNELS:
        return {'ok': False, 'error': 'bad_channel'}
    fake = SimpleNamespace(id=uuid.uuid4(), event=None, recipient=user)
    adapter = get_adapter(channel)
    if getattr(adapter, 'requires_approved_template', False):
        # A real aggregator only sends approved templates: use the bus-arrival one (WhatsApp/SMS) with sample data.
        try:
            if channel == 'voice':
                rendered = render.Rendered(
                    channel='voice', language='en', template_key='kaksha_test_send', title='Test',
                    body=f'This is a test call from Kaksha for {render.clean(organization.name)[:40]}.')
            else:
                sample = SimpleNamespace(event_type='bus_arriving', payload={'stop': 'Test stop'})
                rendered = render.render(sample, channel, 'en', organization.name, 'Test', enforce_approval=True)
        except render.RenderError:
            return {'ok': False, 'error': 'template_not_approved', 'masked_to': mask_contact(phone)}
    else:
        rendered = render.Rendered(channel=channel, language='en', template_key='kaksha_test_send', title='Test',
                                   body=f'Test message from Kaksha for {render.clean(organization.name)[:40]}.')
    result = adapter.send(fake, rendered, phone)
    if result.ok:
        record_usage(organization, channel, 'test_send', adapter.estimate_cost(channel, rendered), when=now,
                     tz_name=hours_mod.get_hours(organization).timezone)
    record_audit(None, organization, 'notify_test_send', ('notifications.TestSend', str(fake.id), ''),
                 extra={'channel': channel, 'ok': result.ok, 'by': user.pk})
    return {'ok': result.ok, 'error': result.error_code, 'masked_to': mask_contact(phone)}
