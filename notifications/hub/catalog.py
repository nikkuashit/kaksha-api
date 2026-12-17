"""
Event catalog: every event type the hub knows, with its default severity, ladder, templates,
required payload keys, audience and dedupe window.

``publish()`` is the ONLY entry point features call:

    from notifications.hub import publish
    publish('fee_overdue', student=student, payload={...}, organization=org)

It returns the NotificationEvent, or None when the hub is off for the school (the caller then
keeps its legacy behaviour; use ``hub_enabled(org)`` to decide up front).
"""
import copy
from dataclasses import dataclass, field
from typing import Callable, Optional

CALL_TASK = 'call_task'
MESSAGE_CHANNELS = ('in_app', 'push', 'whatsapp', 'sms', 'voice')
TASK_ROLES = ('fee_desk', 'class_teacher', 'principal')

# Payload keys that must never travel through a channel (marks, medical, counselling ...).
SENSITIVE_KEY_PARTS = ('mark', 'score', 'grade', 'medical', 'health', 'diagnos', 'allerg', 'counsel',
                       'conduct', 'remark', 'password', 'otp', 'secret', 'token')


# ------------------------------------------------------------------ default ladders (plan 3.1)

DEFAULT_LADDERS = {
    1: [{'channels': ['in_app', 'push'], 'wait_seconds': 0, 'require_ack': False}],
    2: [{'channels': ['in_app', 'push', 'whatsapp'], 'wait_seconds': 600, 'require_ack': False},
        {'channels': ['sms'], 'wait_seconds': 0, 'require_ack': False}],
    3: [{'channels': ['whatsapp', 'push'], 'wait_seconds': 120, 'require_ack': False},
        {'channels': ['sms'], 'wait_seconds': 0, 'require_ack': False}],
    4: [{'channels': ['in_app', 'push', 'whatsapp', 'sms'], 'wait_seconds': 86400, 'require_ack': True},
        {'channels': ['voice'], 'wait_seconds': 86400, 'require_ack': True},
        {'channels': [CALL_TASK], 'wait_seconds': 0, 'require_ack': True, 'assign_role': None}],
    5: [{'channels': ['in_app', 'push', 'whatsapp', 'sms', 'voice'], 'wait_seconds': 600, 'require_ack': True},
        {'channels': ['voice'], 'wait_seconds': 600, 'require_ack': True, 'repeat': 2},
        {'channels': [CALL_TASK], 'wait_seconds': 900, 'require_ack': True, 'assign_role': 'class_teacher'},
        {'channels': [CALL_TASK], 'wait_seconds': 0, 'require_ack': True, 'assign_role': 'principal'}],
}


@dataclass
class EventSpec:
    key: str
    label: str
    default_severity: int
    templates: dict                      # channel -> template key (channels with a template are allowed)
    required_payload: tuple = ()
    min_severity: int = 1
    severity_fn: Optional[Callable] = None   # payload -> severity (overrides default_severity)
    possible_severities: tuple = ()
    audience: str = 'guardians'          # 'guardians' | 'staff:<role>'
    task_role: str = 'principal'         # default CallTask assignee
    dedupe_hours: int = 24
    needs_student: bool = True
    subject_key_fn: Optional[Callable] = None
    recipient_filter: Optional[Callable] = None   # (event, recipient) -> None | {'skip': bool, 'drop_channels': set}
    description: str = ''

    @property
    def channels(self):
        return tuple(self.templates)

    def severity_for(self, payload):
        if self.severity_fn:
            return int(self.severity_fn(payload or {}))
        return self.default_severity

    def severities(self):
        return self.possible_severities or (self.default_severity,)

    def default_subject_key(self, payload):
        return self.subject_key_fn(payload or {}) if self.subject_key_fn else ''


def _tpl(event, channels):
    return {c: f'kaksha_{event}_{c}' for c in channels}


def _fee_overdue_severity(payload):
    try:
        return 4 if int(payload.get('days_overdue', 0)) >= 10 else 2
    except (TypeError, ValueError):
        return 2


def _bus_recipient_filter(event, recipient):
    """Honour BusNotificationPreference (per student first, then the user's general row)."""
    if recipient.user is None or event.student_id is None:
        return None
    from ..models import BusNotificationPreference
    qs = BusNotificationPreference.objects.filter(user=recipient.user)
    prefs = qs.filter(student_id=event.student_id).first() or qs.filter(student__isnull=True).first()
    if prefs is None:
        return None
    if not prefs.notify_on_arrival:
        return {'skip': True}
    drop = set()
    if not prefs.notify_via_push:
        drop.add('push')
    if not prefs.notify_via_sms:
        drop.add('sms')
    return {'drop_channels': drop}


def _date_key(payload):
    return str(payload.get('date', ''))


CATALOG = {s.key: s for s in [
    EventSpec('fee_due_soon', 'Fee due soon', 2, _tpl('fee_due_soon', ('in_app', 'push', 'whatsapp', 'sms')),
              required_payload=('amount', 'due_date'), task_role='fee_desk', dedupe_hours=24,
              description='A fee is due in the next few days.'),
    EventSpec('fee_overdue', 'Fee overdue', 2, _tpl('fee_overdue', ('in_app', 'push', 'whatsapp', 'sms', 'voice')),
              required_payload=('amount', 'days_overdue'), severity_fn=_fee_overdue_severity,
              possible_severities=(2, 4), task_role='fee_desk', dedupe_hours=24,
              description='Severity 2 at first; severity 4 once 10 or more days overdue.'),
    EventSpec('bus_arriving', 'Bus arriving', 3, _tpl('bus_arriving', ('push', 'whatsapp', 'sms')),
              required_payload=('stop',), dedupe_hours=1, recipient_filter=_bus_recipient_filter,
              description='The school bus is at or near the child\'s stop.'),
    EventSpec('child_absent_no_leave', 'Child absent, no leave', 5,
              _tpl('child_absent_no_leave', ('in_app', 'push', 'whatsapp', 'sms', 'voice')),
              required_payload=('date',), min_severity=5, task_role='class_teacher', dedupe_hours=20,
              subject_key_fn=_date_key,
              description='Marked absent with no approved leave: possible safety issue.'),
    EventSpec('child_absent_with_leave_info', 'Child absent (leave on record)', 2,
              _tpl('child_absent_with_leave_info', ('in_app', 'push', 'whatsapp', 'sms')),
              required_payload=('date',), dedupe_hours=20, subject_key_fn=_date_key,
              description='Marked absent but a leave is on record: informational, never a call.'),
    EventSpec('circular_published', 'Circular published', 1, _tpl('circular_published', ('in_app', 'push')),
              required_payload=('circular_title',), needs_student=False, dedupe_hours=24),
    EventSpec('exam_result_published', 'Exam result published', 1,
              _tpl('exam_result_published', ('in_app', 'push')),
              required_payload=('exam_name',), dedupe_hours=24,
              description='Never carries marks; parents open the app.'),
    EventSpec('fee_receipt', 'Fee receipt', 1, _tpl('fee_receipt', ('in_app', 'push')),
              required_payload=('amount', 'receipt_no'), dedupe_hours=1),
    EventSpec('pickup_delay', 'Pickup delay', 3, _tpl('pickup_delay', ('push', 'whatsapp', 'sms')),
              required_payload=(), min_severity=2, dedupe_hours=2),
    EventSpec('emergency_broadcast', 'Emergency broadcast', 5,
              _tpl('emergency_broadcast', ('in_app', 'push', 'whatsapp', 'sms', 'voice')),
              required_payload=('message',), min_severity=5, task_role='principal', dedupe_hours=1,
              needs_student=True, description='School-wide emergency; one event per student.'),
]}


def get_spec(event_type):
    try:
        return CATALOG[event_type]
    except KeyError:
        raise ValueError(f'Unknown notification event type: {event_type!r}')


def ladder_for(spec, severity, policy_ladder=None):
    """The ladder to use: the school's own, else the default for the severity (task role filled in)."""
    ladder = copy.deepcopy(policy_ladder if policy_ladder else DEFAULT_LADDERS[severity])
    out = []
    for step in ladder:
        step = dict(step)
        if CALL_TASK in step['channels'] and not step.get('assign_role'):
            step['assign_role'] = spec.task_role
        out.append(step)
    return out


def check_payload(spec, payload):
    payload = dict(payload or {})
    missing = [k for k in spec.required_payload if k not in payload]
    if missing:
        raise ValueError(f'{spec.key}: missing payload keys {missing}')
    for key in payload:
        low = str(key).lower()
        if any(p in low for p in SENSITIVE_KEY_PARTS):
            raise ValueError(f'{spec.key}: payload key {key!r} looks sensitive and may not be sent')
    return payload


# Made-up example values so the policy screen can show the REAL message text (from texts.py), not a hand-kept copy.
PREVIEW_SAMPLES = {
    'school': 'Kaksha Public School', 'child': 'Aarav', 'amount': '4,500', 'due_date': '20 Dec', 'date': '16 Dec',
    'days_overdue': '12', 'stop': 'Main Market', 'circular_title': 'Annual Day rehearsal', 'exam_name': 'Unit Test 1',
    'receipt_no': 'R-1042', 'message': 'The school is closing early today. Please come to pick up your child.',
}


def preview_texts(event_key):
    """{'en': text, 'hi': text} for one event, filled with the example values. Prefers the SMS wording (the shortest,
    plainest form of the message), then WhatsApp, then the in-app text. Empty when the event has no text."""
    import re
    from .texts import TEXTS
    groups = TEXTS.get(event_key, {})
    out = {}
    for lang in ('en', 'hi'):
        for group in ('sms', 'whatsapp', 'app'):
            entry = groups.get(group, {}).get(lang)
            if entry:
                out[lang] = re.sub(r'{{(\w+)}}', lambda m: PREVIEW_SAMPLES.get(m.group(1), '…'), entry[1])
                break
    return out


def catalog_metadata():
    """For the policy screen: what each event is and which channels it can use."""
    from .render import language_names  # noqa: F401  (keeps render importable here)
    return [{
        'event_type': s.key, 'label': s.label, 'description': s.description,
        'default_severity': s.default_severity, 'min_severity': s.min_severity,
        'severities': list(s.severities()), 'channels': list(s.channels), 'audience': s.audience,
        'task_role': s.task_role, 'dedupe_hours': s.dedupe_hours, 'required_payload': list(s.required_payload),
        'default_ladders': {str(sev): ladder_for(s, sev) for sev in s.severities()},
        'previews': preview_texts(s.key),
    } for s in CATALOG.values()]


def publish(event_type, student=None, payload=None, organization=None, subject_key=None,
            source='', channel_overrides=None):
    """Create the event and its first-step deliveries. See engine.create_event."""
    from . import engine
    return engine.create_event(event_type, student=student, payload=payload, organization=organization,
                               subject_key=subject_key, source=source, channel_overrides=channel_overrides)
