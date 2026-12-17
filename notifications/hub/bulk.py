"""
``publish_many``: one event per student for a school-wide fan-out (circular, results, ...), created in CHUNKS
with a fixed number of queries per chunk (guardians, preferences and duplicates are looked up for the whole chunk,
events and step-0 deliveries are bulk-created). Nothing is sent inline: the cron worker sends the deliveries
(in-app rows included), highest severity first, 200 per pass by default (raise ``--batch`` for big schools).

Same rules as ``engine.create_event``: HubSettings.enabled gate, severity and policy, event-level dedupe
(type + student + subject_key inside the window), recipients, consent is checked by the worker at send time,
guardian channel preferences and language. One summary audit row per chunk (never contacts or text).
"""
from datetime import timedelta

from django.db import transaction

from ..models_hub import (
    EXTERNAL_CHANNELS, GuardianNotificationPreference, NotificationDelivery, NotificationEvent,
)
from . import clock, policy as policy_mod, recipients as rec_mod
from .adapters import mask_contact
from .catalog import CALL_TASK, check_payload, get_spec, ladder_for
from . import engine

DEFAULT_CHUNK = 500


def _prefs_for(recipients_by_student):
    guardians, users = set(), set()
    for recs in recipients_by_student.values():
        for r in recs:
            if r.guardian is not None:
                guardians.add(r.guardian.pk)
            if r.user is not None:
                users.add(r.user.pk)
    by_g = {p.guardian_id: p for p in GuardianNotificationPreference.all_objects.filter(guardian_id__in=guardians)} \
        if guardians else {}
    by_u = {p.user_id: p for p in GuardianNotificationPreference.all_objects.filter(user_id__in=users)} \
        if users else {}
    return by_g, by_u


def _step0_deliveries(event, recs, step, spec, cfg, org, prefs, now):
    by_g, by_u = prefs
    out = []
    for rec in recs:
        tweak = spec.recipient_filter(event, rec) if spec.recipient_filter else None
        if tweak and tweak.get('skip'):
            continue
        drop = set((tweak or {}).get('drop_channels') or ())
        pref = (by_g.get(rec.guardian.pk) if rec.guardian is not None else None) or \
            (by_u.get(rec.user.pk) if rec.user is not None else None)
        if pref and pref.preferred_channels and event.severity <= 3:
            drop |= {c for c in step['channels'] if c in EXTERNAL_CHANNELS and c not in pref.preferred_channels}
        language = rec_mod.language_from_pref(cfg, org, pref)
        for channel in step['channels']:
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
            d = NotificationDelivery(
                organization=org, event=event, recipient=rec.user, guardian=rec.guardian,
                contact_masked=mask_contact(rec.phone if channel in EXTERNAL_CHANNELS else ''),
                channel=channel, language=language, template_key=spec.templates[channel], status=status,
                error_code=err, scheduled_for=now, attempt=1, ladder_step=0)
            if status == 'skipped':
                engine._arm(d, event, now, immediate=True)
            out.append(d)
    return out


def publish_many(event_type, students, payload=None, organization=None, subject_key=None, source='',
                 channel_overrides=None, chunk_size=DEFAULT_CHUNK):
    """Publish ``event_type`` once per student. Returns None when the hub is off for the school, else
    {'events': n, 'deliveries': n, 'duplicates': n, 'no_recipients': n}. Never one query per student.
    A student nobody can be told about gets no event (counted in ``no_recipients``)."""
    spec = get_spec(event_type)
    payload = check_payload(spec, payload)
    students = list(students)
    org = organization or (students[0].organization if students else None)
    if org is None:
        return None
    if any(s.organization_id != org.id for s in students):
        raise ValueError('a student belongs to a different school')
    cfg = engine.hub_settings(org)
    if not (cfg and cfg.enabled and engine._feature_available(org)):
        return None
    eff = policy_mod.effective(org, event_type)
    severity = policy_mod.resolve_severity(spec, payload, eff)
    if not eff['enabled'] and severity < 5:
        return None
    if subject_key is None:
        subject_key = spec.default_subject_key(payload)
    now = clock.now()
    window_start = now - timedelta(hours=spec.dedupe_hours)
    ladder = engine._apply_overrides(ladder_for(spec, severity, eff['ladder']), channel_overrides or {},
                                     eff['calls_allowed'] or severity >= 5)
    summary = {'events': 0, 'deliveries': 0, 'duplicates': 0, 'no_recipients': 0}
    if not ladder or CALL_TASK in ladder[0]['channels']:
        return summary
    step = ladder[0]
    for i in range(0, len(students), chunk_size):
        chunk = students[i:i + chunk_size]
        dup_ids = set(NotificationEvent.all_objects.filter(
            organization=org, event_type=event_type, subject_key=subject_key[:120], created_at__gte=window_start,
            student__in=chunk, deliveries__isnull=False).values_list('student_id', flat=True))
        todo = [s for s in chunk if s.pk not in dup_ids]
        summary['duplicates'] += len(chunk) - len(todo)
        if not todo:
            continue
        recipients = rec_mod.resolve_guardians_bulk(todo, severity)
        prefs = _prefs_for(recipients)
        events, deliveries = [], []
        for st in todo:
            if getattr(st, 'deleted_at', None) is not None:
                continue
            e = NotificationEvent(organization=org, event_type=event_type, severity=severity, student=st,
                                  subject_key=subject_key[:120], payload=payload, source=source[:50], ladder=ladder,
                                  created_at=now)
            made = _step0_deliveries(e, recipients.get(st.pk, []), step, spec, cfg, org, prefs, now)
            if made:                       # nobody to tell: no empty event (a later publish can still reach them)
                events.append(e)
                deliveries += made
            else:
                summary['no_recipients'] += 1
        if not events:
            continue
        with transaction.atomic():
            NotificationEvent.all_objects.bulk_create(events)
            # created_at follows the injectable clock (in production now == real now), like create_event
            NotificationEvent.all_objects.filter(pk__in=[e.pk for e in events]).update(created_at=now)
            NotificationDelivery.all_objects.bulk_create(deliveries)
        summary['events'] += len(events)
        summary['deliveries'] += len(deliveries)
        engine.record_audit(None, org, 'notify_event_batch', ('notifications.NotificationEvent', '', ''),
                            extra={'event_type': event_type, 'severity': severity, 'source': source[:50],
                                   'events': len(events), 'deliveries': len(deliveries)})
    return summary
