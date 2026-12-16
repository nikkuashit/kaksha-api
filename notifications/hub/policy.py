"""Effective policy (platform defaults merged with a school's override) and guardrail validation."""
from .catalog import CALL_TASK, CATALOG, DEFAULT_LADDERS, TASK_ROLES, get_spec, ladder_for
from ..models_hub import NotificationPolicy

MAX_STEPS = 6
MAX_WAIT = 7 * 86400
SEV5_REQUIRED = ('whatsapp', 'sms', 'voice', CALL_TASK)


def get_policy(organization, event_type):
    return NotificationPolicy.all_objects.filter(organization=organization, event_type=event_type).first()


def effective(organization, event_type, policy=None):
    """dict: enabled, calls_allowed, severity_override, ladder (None = default), customised."""
    policy = policy if policy is not None else get_policy(organization, event_type)
    if policy is None:
        return {'enabled': True, 'calls_allowed': True, 'severity_override': None, 'ladder': None,
                'customised': False}
    return {'enabled': policy.enabled, 'calls_allowed': policy.calls_allowed,
            'severity_override': policy.severity_override, 'ladder': policy.ladder or None, 'customised': True}


def resolve_severity(spec, payload, eff):
    sev = spec.severity_for(payload)
    if eff.get('severity_override'):
        sev = max(int(eff['severity_override']), spec.min_severity)
    return max(1, min(5, sev))


def validate_policy(event_type, severity_override=None, ladder=None, enabled=True, calls_allowed=True):
    """-> list of error strings (empty = valid)."""
    errors = []
    if event_type not in CATALOG:
        return [f'Unknown event type {event_type!r}.']
    spec = get_spec(event_type)
    if severity_override is not None:
        if not isinstance(severity_override, int) or isinstance(severity_override, bool) \
                or not (1 <= severity_override <= 5):
            errors.append('severity must be a whole number from 1 to 5.')
        elif severity_override < spec.min_severity:
            errors.append(f'{spec.label} cannot be set below severity {spec.min_severity}.')
    sevs = [severity_override] if isinstance(severity_override, int) and not isinstance(severity_override, bool) \
        and 1 <= severity_override <= 5 else list(spec.severities())
    sevs = [max(s, spec.min_severity) for s in sevs]
    allowed = set(spec.channels) | {CALL_TASK}
    if ladder is not None:
        if not isinstance(ladder, list) or not ladder:
            errors.append('ladder must be a non-empty list of steps.')
            ladder = None
        elif len(ladder) > MAX_STEPS:
            errors.append(f'ladder can have at most {MAX_STEPS} steps.')
            ladder = None
    if ladder is not None:
        for i, step in enumerate(ladder):
            where = f'step {i + 1}'
            if not isinstance(step, dict):
                errors.append(f'{where}: must be an object.')
                continue
            chans = step.get('channels')
            if not isinstance(chans, list) or not chans or not all(isinstance(c, str) for c in chans):
                errors.append(f'{where}: channels must be a non-empty list.')
                continue
            bad = [c for c in chans if c not in allowed]
            if bad:
                errors.append(f'{where}: channel(s) {bad} not available for {spec.label}.')
            if len(set(chans)) != len(chans):
                errors.append(f'{where}: duplicate channels.')
            if CALL_TASK in chans:
                if chans != [CALL_TASK]:
                    errors.append(f'{where}: a call task step cannot mix other channels.')
                role = step.get('assign_role')
                if role is not None and role not in TASK_ROLES:
                    errors.append(f'{where}: assign_role must be one of {list(TASK_ROLES)}.')
            w = step.get('wait_seconds', 0)
            if not isinstance(w, int) or isinstance(w, bool) or not (0 <= w <= MAX_WAIT):
                errors.append(f'{where}: wait_seconds must be 0 to {MAX_WAIT}.')
            if not isinstance(step.get('require_ack', False), bool):
                errors.append(f'{where}: require_ack must be true or false.')
            rep = step.get('repeat', 1)
            if not isinstance(rep, int) or isinstance(rep, bool) or not (1 <= rep <= 5):
                errors.append(f'{where}: repeat must be 1 to 5.')
        if not errors and ladder[0]['channels'] == [CALL_TASK]:
            errors.append('The first step must send a message, not only create a call task.')
    if ladder is None and severity_override is not None and not errors:
        unavailable = sorted({c for st in DEFAULT_LADDERS[max(severity_override, spec.min_severity)]
                              for c in st['channels']} - allowed - {'in_app', 'push'})
        if unavailable:
            errors.append(f'{spec.label} has no {unavailable} message, so the standard severity '
                          f'{severity_override} ladder does not fit: choose a custom ladder.')
    # Guardrails for critical (severity 5) events
    if 5 in sevs:
        if not enabled:
            errors.append('A critical (severity 5) event cannot be switched off.')
        if not calls_allowed:
            errors.append('Calls cannot be disallowed for a critical (severity 5) event.')
        eff_ladder = ladder if ladder is not None else DEFAULT_LADDERS[5]
        if not errors:
            union = {c for st in eff_ladder for c in st['channels']}
            missing = [c for c in SEV5_REQUIRED if c not in union]
            if missing:
                errors.append(f'A critical event must keep these channels: {missing} '
                              '(WhatsApp, SMS, voice call and a call task).')
            first = set(eff_ladder[0]['channels'])
            if not {'whatsapp', 'sms'} <= first:
                errors.append('A critical event must send WhatsApp and SMS in its first step.')
            if not eff_ladder[0].get('require_ack', False):
                errors.append('A critical event must require acknowledgement in its first step.')
            if not any(CALL_TASK in st['channels'] and st.get('assign_role') in (None, 'class_teacher', 'principal')
                       for st in eff_ladder):
                errors.append('A critical event must end with a call task for school staff.')
    return errors


def default_ladder_view(spec, severity):
    return ladder_for(spec, severity)
