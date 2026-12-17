"""Notification Hub API (mounted at /notifications/hub/). See notifications/HUB.md for examples."""
import datetime as dt
import json
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Count, Sum
from django.http import HttpResponse
from django.utils.html import escape
from rest_framework import serializers, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import get_role, SUPER_ADMIN, SCHOOL_ADMIN, SCHOOL_STAFF, ACCOUNTANT, CLERK, PARENT
from tenants.audit import record_audit
from tenants.mixins import require_organization
from tenants.permissions import IsSameTenant

from ..models_hub import (
    CHANNELS, CallTask, ChannelConsent, GuardianNotificationPreference, HubSettings, NotificationDelivery,
    NotificationEvent, NotificationPolicy, SchoolHours, UsageLedger, usage_period,
)
from . import clock, engine, hours as hours_mod, policy as policy_mod, recipients as rec_mod, tokens
from .adapters import get_provider_for_webhook, mask_contact, provider_name
from .catalog import CATALOG, DEFAULT_LADDERS, catalog_metadata, ladder_for
from .render import LANGUAGES
from . import templatemap

HUB_STAFF_ROLES = (SCHOOL_ADMIN, SCHOOL_STAFF, ACCOUNTANT, CLERK, SUPER_ADMIN)
TASK_ROLES_FOR = {'fee_desk': (ACCOUNTANT,), 'principal': (SCHOOL_ADMIN,), 'class_teacher': ()}


class _Roles(BasePermission):
    roles = ()

    def has_permission(self, request, view):
        return get_role(request.user) in self.roles


class IsHubAdmin(_Roles):
    message = 'Only school administrators can do this.'
    roles = (SCHOOL_ADMIN, SUPER_ADMIN)


class IsHubStaff(_Roles):
    message = 'Only school staff can do this.'
    roles = HUB_STAFF_ROLES


class IsGuardian(_Roles):
    message = 'Only parents can do this.'
    roles = (PARENT,)


class HubView(APIView):
    """Authenticated, same-school, throttled. Subclasses add a role permission."""
    throttle_scope = 'notify_hub'
    permission_classes = [IsAuthenticated, IsSameTenant]


def _admin_view(*perms):
    return [IsAuthenticated, IsSameTenant, *perms]


def _err(detail, code=status.HTTP_400_BAD_REQUEST, **extra):
    return Response({'detail': detail, **extra}, status=code)


# ------------------------------------------------------------------ settings


class HoursSerializer(serializers.ModelSerializer):
    class Meta:
        model = SchoolHours
        fields = ['working_weekdays', 'open_time', 'close_time', 'timezone', 'closed_dates',
                  'message_window_start', 'message_window_end']

    def validate_working_weekdays(self, v):
        if not isinstance(v, list) or not all(isinstance(i, int) and not isinstance(i, bool) and 0 <= i <= 6
                                              for i in v):
            raise serializers.ValidationError('A list of weekday numbers 0 (Monday) to 6 (Sunday).')
        return sorted(set(v))

    def validate_timezone(self, v):
        try:
            ZoneInfo(v)
        except Exception:
            raise serializers.ValidationError('Unknown time zone.')
        return v

    def validate_closed_dates(self, v):
        try:
            return [dt.date.fromisoformat(str(x)).isoformat() for x in v]
        except Exception:
            raise serializers.ValidationError('A list of ISO dates (YYYY-MM-DD).')

    def validate(self, attrs):
        def g(k):
            if k in attrs:
                return attrs[k]
            return getattr(self.instance, k) if self.instance else SchoolHours._meta.get_field(k).default
        o, c = g('open_time'), g('close_time')
        if o and c and o >= c:
            raise serializers.ValidationError('Opening time must be before closing time.')
        a, b = g('message_window_start'), g('message_window_end')
        if a and b and a >= b:
            raise serializers.ValidationError('The message window must start before it ends.')
        return attrs


class HubSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = HubSettings
        fields = ['enabled', 'daily_cap_per_channel', 'monthly_cost_cap', 'alert_threshold_percent',
                  'assume_consent_for_transactional', 'default_language']

    def validate_daily_cap_per_channel(self, v):
        if not isinstance(v, dict):
            raise serializers.ValidationError('An object like {"whatsapp": 500}.')
        for k, n in v.items():
            if k not in CHANNELS:
                raise serializers.ValidationError(f'Unknown channel {k!r}.')
            if not isinstance(n, int) or isinstance(n, bool) or n < 0:
                raise serializers.ValidationError(f'{k}: a whole number, 0 or more.')
        return v

    def validate_monthly_cost_cap(self, v):
        if v is not None and v < 0:
            raise serializers.ValidationError('Must not be negative.')
        return v

    def validate_alert_threshold_percent(self, v):
        if not 1 <= v <= 100:
            raise serializers.ValidationError('1 to 100.')
        return v

    def validate_default_language(self, v):
        if v and v not in LANGUAGES:
            raise serializers.ValidationError(f'One of {sorted(LANGUAGES)} or empty.')
        return v


def _settings_payload(org):
    cfg = engine.hub_settings(org) or HubSettings(organization=org)
    hours = hours_mod.get_hours(org)
    return {**HubSettingsSerializer(cfg).data, 'hours': HoursSerializer(hours).data,
            'provider': provider_name(), 'languages': LANGUAGES}


class SettingsView(HubView):
    permission_classes = _admin_view(IsHubAdmin)

    def get(self, request):
        return Response(_settings_payload(require_organization(request)))

    def patch(self, request):
        org = require_organization(request)
        if not isinstance(request.data, dict):
            return _err('An object is required.')
        data = {k: v for k, v in request.data.items() if k != 'hours'}
        cfg = HubSettings.all_objects.filter(organization=org).first()
        before = HubSettingsSerializer(cfg or HubSettings(organization=org)).data
        s = HubSettingsSerializer(cfg, data=data, partial=True)
        s.is_valid(raise_exception=True)
        hs = None
        if 'hours' in request.data:
            if not isinstance(request.data['hours'], dict):
                return _err('hours must be an object.')
            existing = SchoolHours.all_objects.filter(organization=org).first()
            hs = HoursSerializer(existing, data=request.data['hours'], partial=True)
            hs.is_valid(raise_exception=True)
        with transaction.atomic():
            s.save(organization=org) if cfg is None else s.save()
            if hs is not None:
                hs.save(organization=org) if hs.instance is None else hs.save()
        after = _settings_payload(org)
        record_audit(request, org, 'update', ('notifications.HubSettings', str(org.pk), ''),
                     before=before, after={k: after[k] for k in before})
        return Response(after)


# ------------------------------------------------------------------ policies


def _policy_row(org, key, row=None):
    spec = CATALOG[key]
    eff = policy_mod.effective(org, key, row if row is not None else None)
    sev = eff['severity_override'] or spec.default_severity
    sev = max(sev, spec.min_severity)
    return {
        'event_type': key, 'label': spec.label, 'default_severity': spec.default_severity,
        'severity_override': eff['severity_override'], 'severity': sev,
        'enabled': eff['enabled'], 'calls_allowed': eff['calls_allowed'], 'customised': eff['customised'],
        'ladder': eff['ladder'] or ladder_for(spec, sev),
        'default_ladder': ladder_for(spec, sev), 'custom_ladder': eff['ladder'],
    }


def _apply_policy(request, org, key, body):
    """Validate and save one event's override; returns errors or None."""
    if not isinstance(body, dict):
        return ['An object is required.']
    row = NotificationPolicy.all_objects.filter(organization=org, event_type=key).first()
    if body.get('reset') is True:
        if row:
            row.delete()
            record_audit(request, org, 'delete', ('notifications.NotificationPolicy', str(row.pk), key))
        return None
    cur = policy_mod.effective(org, key, row)
    sev = body.get('severity_override', cur['severity_override'])
    ladder = body.get('ladder', cur['ladder'])
    enabled = body.get('enabled', cur['enabled'])
    calls = body.get('calls_allowed', cur['calls_allowed'])
    if not isinstance(enabled, bool) or not isinstance(calls, bool):
        return ['enabled and calls_allowed must be true or false.']
    errors = policy_mod.validate_policy(key, sev, ladder, enabled, calls)
    if errors:
        return errors
    before = {'severity_override': cur['severity_override'], 'ladder': cur['ladder'],
              'enabled': cur['enabled'], 'calls_allowed': cur['calls_allowed']}
    row = row or NotificationPolicy(organization=org, event_type=key)
    row.severity_override, row.ladder, row.enabled, row.calls_allowed = sev, ladder or None, enabled, calls
    row.updated_by = request.user
    row.save()
    record_audit(request, org, 'update', ('notifications.NotificationPolicy', str(row.pk), key), before=before,
                 after={'severity_override': sev, 'ladder': ladder, 'enabled': enabled, 'calls_allowed': calls})
    return None


class PoliciesView(HubView):
    permission_classes = _admin_view(IsHubAdmin)

    def get(self, request):
        org = require_organization(request)
        rows = {p.event_type: p for p in NotificationPolicy.all_objects.filter(organization=org)}
        return Response({'results': [_policy_row(org, k, rows.get(k)) for k in CATALOG],
                         'catalog': catalog_metadata()})

    def patch(self, request):
        org = require_organization(request)
        body = request.data
        if not isinstance(body, dict) or not body:
            return _err('Send an object keyed by event type.')
        unknown = [k for k in body if k not in CATALOG]
        if unknown:
            return _err(f'Unknown event type(s): {unknown}', code=status.HTTP_400_BAD_REQUEST)
        errors = {}
        with transaction.atomic():
            for k, v in body.items():
                e = _apply_policy(request, org, k, v)
                if e:
                    errors[k] = e
            if errors:
                transaction.set_rollback(True)
        if errors:
            return Response({'detail': 'Invalid policy.', 'errors': errors}, status=400)
        return self.get(request)


class PolicyDetailView(HubView):
    permission_classes = _admin_view(IsHubAdmin)

    def _row(self, org, event_type):
        return _policy_row(org, event_type, NotificationPolicy.all_objects.filter(
            organization=org, event_type=event_type).first())

    def get(self, request, event_type):
        if event_type not in CATALOG:
            return _err('Unknown event type.', status.HTTP_404_NOT_FOUND)
        return Response({**self._row(require_organization(request), event_type),
                         'catalog': [c for c in catalog_metadata() if c['event_type'] == event_type][0]})

    def patch(self, request, event_type):
        if event_type not in CATALOG:
            return _err('Unknown event type.', status.HTTP_404_NOT_FOUND)
        org = require_organization(request)
        errors = _apply_policy(request, org, event_type, request.data)
        if errors:
            return Response({'detail': 'Invalid policy.', 'errors': errors}, status=400)
        return Response(self._row(org, event_type))


# ------------------------------------------------------------------ usage


class UsageView(HubView):
    permission_classes = _admin_view(IsHubAdmin)

    def get(self, request):
        org = require_organization(request)
        hrs = hours_mod.get_hours(org)
        period = request.query_params.get('period') or usage_period(clock.now(), hrs.timezone)
        try:
            y, m = period.split('-')
            if not (len(y) == 4 and len(m) == 2 and 1 <= int(m) <= 12):
                raise ValueError
        except ValueError:
            return _err('period must look like 2026-12.')
        cfg = engine.hub_settings(org) or HubSettings(organization=org)
        rows = UsageLedger.all_objects.filter(organization=org, period=period)
        today_start = hours_mod.start_of_local_day(hrs, clock.now())
        sent_today = dict(NotificationDelivery.all_objects.filter(
            organization=org, sent_at__gte=today_start).values_list('channel').annotate(n=Count('id')))
        by_channel = {}
        for r in rows:
            c = by_channel.setdefault(r.channel, {'count': 0, 'est_cost': Decimal('0')})
            c['count'] += r.count
            c['est_cost'] += r.est_cost
        channels = []
        for ch in CHANNELS:
            cap = (cfg.daily_cap_per_channel or {}).get(ch)
            used = sent_today.get(ch, 0)
            c = by_channel.get(ch, {'count': 0, 'est_cost': Decimal('0')})
            channels.append({
                'channel': ch, 'unit': 'minutes' if ch == 'voice' else 'messages',
                'count': c['count'], 'est_cost': str(c['est_cost']),
                'daily_cap': cap, 'sent_today': used,
                'daily_percent_used': round(used * 100 / cap, 1) if cap else None})
        total = sum((c['est_cost'] for c in by_channel.values()), Decimal('0'))
        cap = cfg.monthly_cost_cap
        by_event = [{'event_type': r['event_type'] or None, 'channel': r['channel'], 'count': r['count'],
                     'est_cost': str(r['est_cost'])}
                    for r in rows.order_by('channel', 'event_type').values('event_type', 'channel', 'count', 'est_cost')]
        return Response({
            'period': period, 'channels': channels, 'by_event': by_event, 'total_est_cost': str(total),
            'monthly_cost_cap': str(cap) if cap is not None else None,
            'monthly_percent_used': round(float(total) * 100 / float(cap), 1) if cap else None,
            'alert_threshold_percent': cfg.alert_threshold_percent})


# ------------------------------------------------------------------ events timeline


def _can_see_student(user, student):
    role = get_role(user)
    if role in (SCHOOL_ADMIN, SUPER_ADMIN):
        return True
    if role == SCHOOL_STAFF:
        return user in rec_mod.staff_for_role(student.organization, 'class_teacher', student)
    return False


def _delivery_json(d):
    return {'id': str(d.id), 'channel': d.channel, 'status': d.status, 'language': d.language,
            'template_key': d.template_key, 'contact_masked': d.contact_masked,
            'guardian': f'{d.guardian.first_name} {d.guardian.last_name}'.strip() if d.guardian_id else None,
            'provider': d.provider, 'error_code': d.error_code, 'cost_estimate': str(d.cost_estimate),
            'attempt': d.attempt, 'ladder_step': d.ladder_step, 'scheduled_for': d.scheduled_for,
            'sent_at': d.sent_at, 'delivered_at': d.delivered_at, 'read_at': d.read_at,
            'acknowledged_at': d.acknowledged_at, 'escalate_after': d.escalate_after}


class EventsView(HubView):
    permission_classes = _admin_view(IsHubStaff)

    def get(self, request):
        from academics.models import Student
        org = require_organization(request)
        sid = request.query_params.get('student')
        qs = NotificationEvent.all_objects.filter(organization=org)
        if sid:
            try:
                student = Student.all_objects.filter(organization=org, pk=sid).first()
            except Exception:
                student = None
            if student is None:
                return _err('Student not found.', status.HTTP_404_NOT_FOUND)
            if not _can_see_student(request.user, student):
                return _err('You cannot see this student\'s notifications.', status.HTTP_403_FORBIDDEN)
            qs = qs.filter(student=student)
        elif get_role(request.user) not in (SCHOOL_ADMIN, SUPER_ADMIN):
            return _err('Pass ?student=<id>.', status.HTTP_403_FORBIDDEN)
        events = list(qs.select_related('student').prefetch_related('deliveries__guardian')[:100])
        return Response({'results': [{
            'id': str(e.id), 'event_type': e.event_type, 'severity': e.severity, 'source': e.source,
            'student': str(e.student_id) if e.student_id else None, 'subject_key': e.subject_key,
            'created_at': e.created_at, 'acknowledged_at': e.acknowledged_at,
            'acknowledged_via': e.acknowledged_via,
            'deliveries': [_delivery_json(d) for d in e.deliveries.all()],
        } for e in events]})


# ------------------------------------------------------------------ acknowledgement


class AcknowledgeView(HubView):
    permission_classes = _admin_view(IsHubStaff)

    def post(self, request, pk):
        org = require_organization(request)
        d = NotificationDelivery.all_objects.select_related('event', 'organization').filter(
            organization=org, pk=pk).first()
        if d is None:
            return _err('Not found.', status.HTTP_404_NOT_FOUND)
        won = engine.acknowledge_delivery(d, 'staff', by_user=request.user)
        return Response({'acknowledged': True, 'changed': won})


class PublicAckView(APIView):
    """Link inside WhatsApp/SMS. GET shows a confirm page (link previews must not acknowledge);
    POST acknowledges. Signed, expiring, one-time."""
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = 'notify_ack'

    def _lookup(self, token):
        did, state = tokens.read_token(token, clock.now())
        if state == 'invalid' or did is None:
            return None, 'invalid'
        d = NotificationDelivery.all_objects.select_related('event', 'organization').filter(pk=did).first()
        if d is None:
            return None, 'invalid'
        if state == 'expired':
            return d, 'expired'
        if d.event.acknowledged_at or d.acknowledged_at:
            return d, 'used'
        return d, 'ok'

    @staticmethod
    def _page(msg, form=False):
        body = f'<p>{escape(msg)}</p>'
        if form:
            body += '<form method="post"><button type="submit">Yes, I have seen this</button></form>'
        return HttpResponse(f'<!doctype html><meta charset="utf-8"><meta name="viewport" '
                            f'content="width=device-width"><title>Kaksha</title>{body}')

    @staticmethod
    def _wants_json(request):
        """JSON when the caller lists it before HTML (the web page does); plain browser visits get the HTML page."""
        accept = request.headers.get('Accept', '')
        if 'application/json' not in accept:
            return False
        return 'text/html' not in accept or accept.index('application/json') < accept.index('text/html')

    def get(self, request, token):
        d, state = self._lookup(token)
        if self._wants_json(request):
            # The web page asks for JSON so it can greet the parent by the child's FIRST name (never more).
            codes = {'invalid': 404, 'expired': 410, 'used': 410}
            if state != 'ok':
                return Response({'detail': f'Link {state}.'}, status=codes[state])
            student = d.event.student if d.event_id and getattr(d.event, 'student_id', None) else None
            return Response({'state': 'ready', 'school_name': d.organization.name,
                             'child_first_name': (student.first_name or '').strip() if student else ''})
        if state == 'invalid':
            return HttpResponse(self._page('This link is not valid.').content, status=404)
        if state == 'expired':
            return HttpResponse(self._page('This link has expired.').content, status=410)
        if state == 'used':
            return HttpResponse(self._page('This was already confirmed. Thank you.').content, status=410)
        return self._page(f'Please confirm that you have seen the message from {d.organization.name}.', form=True)

    def post(self, request, token):
        d, state = self._lookup(token)
        wants_json = 'application/json' in request.headers.get('Accept', '')
        codes = {'invalid': 404, 'expired': 410, 'used': 410}
        if state != 'ok':
            if wants_json:
                return Response({'detail': f'Link {state}.'}, status=codes[state])
            return HttpResponse(self._page(f'This link is {state}.').content, status=codes[state])
        engine.acknowledge_delivery(d, 'link', now=clock.now())
        if wants_json:
            return Response({'acknowledged': True})
        return self._page('Thank you, the school has been told.')


# ------------------------------------------------------------------ call tasks


def _masked_contacts(contacts):
    return [{**c, 'phone': mask_contact(c.get('phone', ''))} for c in (contacts or []) if isinstance(c, dict)]


def _task_json(t, with_phone=False):
    """Numbers are masked unless ``with_phone``: the full number only leaves the server through the audited
    ``reveal`` action, so it never sits in a page nobody asked to call from."""
    phone = t.guardian_phone if with_phone else mask_contact(t.guardian_phone)
    contacts = t.contacts if with_phone else _masked_contacts(t.contacts)
    return {
        'id': str(t.id), 'status': t.status, 'reason': t.reason, 'assigned_role': t.assigned_role,
        'assigned_to': t.assigned_to_id, 'student': str(t.student_id) if t.student_id else None,
        'student_name': t.student.first_name if t.student_id else None,
        'guardian_name': t.guardian_name, 'guardian_phone': phone,
        'contacts': contacts, 'phone_masked': not with_phone, 'due_at': t.due_at, 'notes': t.notes,
        'outcome': t.outcome, 'completed_at': t.completed_at, 'created_at': t.created_at,
        'event_type': t.event.event_type if t.event_id else None,
        'severity': t.event.severity if t.event_id else None}


def _task_visible_q(user):
    """Tasks this user may see: all for the principal/admin, else assigned to them or their role queue."""
    from django.db.models import Q
    role = get_role(user)
    if role in (SCHOOL_ADMIN, SUPER_ADMIN):
        return Q()
    q = Q(assigned_to=user)
    pool = [r for r, roles in TASK_ROLES_FOR.items() if role in roles]
    if pool:
        q |= Q(assigned_to__isnull=True, assigned_role__in=pool)
    return q


class CallTasksView(HubView):
    permission_classes = _admin_view(IsHubStaff)

    def get(self, request):
        org = require_organization(request)
        qs = CallTask.all_objects.filter(organization=org).filter(_task_visible_q(request.user))
        st = request.query_params.get('status')
        if st:
            if st not in dict(CallTask.STATUS_CHOICES):
                return _err('Unknown status.')
            qs = qs.filter(status=st)
        if request.query_params.get('mine') in ('1', 'true', 'True'):
            qs = qs.filter(assigned_to=request.user)
        qs = qs.select_related('student', 'event').order_by('due_at', 'created_at')[:200]
        return Response({'results': [_task_json(t) for t in qs]})


class CallTaskActionView(HubView):
    permission_classes = _admin_view(IsHubStaff)
    task_action = ''

    def _task(self, request, pk, lock=False):
        org = require_organization(request)
        return CallTask.all_objects.select_related('event', 'student').filter(
            organization=org, pk=pk).filter(_task_visible_q(request.user)).first()

    def post(self, request, pk):
        t = self._task(request, pk)
        if t is None:
            return _err('Not found.', status.HTTP_404_NOT_FOUND)
        return getattr(self, f'do_{self.task_action}')(request, t)

    def _audit(self, request, t, action, **extra):
        record_audit(request, t.organization, f'call_task_{action}', t, extra=extra)

    def do_claim(self, request, t):
        if t.status not in ('open', 'in_progress'):
            return _err('This task is already closed.', status.HTTP_409_CONFLICT)
        won = CallTask.all_objects.filter(pk=t.pk, status__in=('open', 'in_progress')).filter(
            assigned_to__isnull=True).update(assigned_to=request.user, status='in_progress')
        if not won and t.assigned_to_id != request.user.pk:
            return _err('Someone else already took this task.', status.HTTP_409_CONFLICT)
        CallTask.all_objects.filter(pk=t.pk).update(status='in_progress')
        t.refresh_from_db()
        self._audit(request, t, 'claim')
        return Response(_task_json(t))

    def do_complete(self, request, t):
        if t.status in ('done', 'cancelled'):
            return _err('This task is already closed.', status.HTTP_409_CONFLICT)
        notes = str(request.data.get('notes') or '').strip()
        if not notes:
            return _err('Notes are required to complete a call task.', notes=['This field is required.'])
        outcome = request.data.get('outcome') or 'reached'
        if outcome not in dict(CallTask.OUTCOME_CHOICES):
            return _err('outcome must be one of: reached, no_answer, wrong_number, promised_to_pay, other.')
        now = clock.now()
        t.status, t.notes, t.outcome = 'done', notes[:2000], outcome
        t.completed_by, t.completed_at = request.user, now
        if t.assigned_to_id is None:
            t.assigned_to = request.user
        t.save()
        self._audit(request, t, 'complete', outcome=outcome)
        if outcome == 'reached' and t.event_id:
            engine.acknowledge_event(t.event, 'call_task', by_user=request.user, now=now)
        elif outcome in CallTask.UNREACHED_OUTCOMES and t.event_id:
            engine.advance_task(t, now, any_status=True)
        return Response(_task_json(t))

    def do_reveal(self, request, t):
        """The full phone number(s) of an OPEN task, for the person who is about to call. Every reveal is audited."""
        if t.status in ('done', 'cancelled'):
            return _err('This task is already closed.', status.HTTP_409_CONFLICT)
        self._audit(request, t, 'reveal', contacts=len(t.contacts or []) or (1 if t.guardian_phone else 0))
        return Response({'id': str(t.id), 'guardian_phone': t.guardian_phone, 'contacts': t.contacts or []})

    def do_reassign(self, request, t):
        if get_role(request.user) not in (SCHOOL_ADMIN, SUPER_ADMIN):
            return _err('Only school administrators can reassign.', status.HTTP_403_FORBIDDEN)
        if t.status in ('done', 'cancelled'):
            return _err('This task is already closed.', status.HTTP_409_CONFLICT)
        from accounts.models import UserProfile
        profile = UserProfile.objects.filter(
            organization=t.organization, user_id=request.data.get('assigned_to'), user__is_active=True,
            role__in=HUB_STAFF_ROLES).select_related('user').first() if str(
            request.data.get('assigned_to') or '').isdigit() else None
        if profile is None:
            return _err('Pick a staff member of this school.', assigned_to=['Not a staff member of this school.'])
        t.assigned_to = profile.user
        t.save(update_fields=['assigned_to', 'updated_at'])
        self._audit(request, t, 'reassign', to=profile.user_id)
        return Response(_task_json(t))


class ClaimView(CallTaskActionView):
    task_action = 'claim'


class CompleteView(CallTaskActionView):
    task_action = 'complete'


class ReassignView(CallTaskActionView):
    task_action = 'reassign'


class RevealView(CallTaskActionView):
    task_action = 'reveal'


# ------------------------------------------------------------------ guardian self-service


def _my_guardian(request):
    profile = getattr(request.user, 'profile', None)
    g = getattr(profile, 'parent_record', None) if profile else None
    if g is None or g.deleted_at is not None or g.organization_id != profile.organization_id:
        return None
    return g


class MyPreferencesView(HubView):
    permission_classes = _admin_view(IsGuardian)

    def _payload(self, g):
        pref = GuardianNotificationPreference.all_objects.filter(guardian=g).first()
        consents = {c.channel: c.status for c in ChannelConsent.all_objects.filter(guardian=g)}
        cfg = engine.hub_settings(g.organization)
        return {'language': pref.language if pref else '', 'preferred_channels': pref.preferred_channels if pref else [],
                'effective_language': rec_mod.language_for(cfg, g.organization, g),
                'consents': {ch: consents.get(ch, 'unknown') for ch in CHANNELS},
                'languages': LANGUAGES}

    def get(self, request):
        g = _my_guardian(request)
        if g is None:
            return _err('No guardian record is linked to this login.', status.HTTP_404_NOT_FOUND)
        return Response(self._payload(g))

    def patch(self, request):
        g = _my_guardian(request)
        if g is None:
            return _err('No guardian record is linked to this login.', status.HTTP_404_NOT_FOUND)
        data = request.data
        errors = {}
        lang = data.get('language')
        if lang is not None and lang != '' and lang not in LANGUAGES:
            errors['language'] = [f'One of {sorted(LANGUAGES)}.']
        chans = data.get('preferred_channels')
        if chans is not None and (not isinstance(chans, list) or any(c not in CHANNELS for c in chans)):
            errors['preferred_channels'] = [f'A list of {list(CHANNELS)}.']
        consents = data.get('consents')
        if consents is not None:
            if not isinstance(consents, dict) or any(
                    k not in CHANNELS or v not in ('opted_in', 'opted_out') for k, v in consents.items()):
                errors['consents'] = ['An object like {"whatsapp": "opted_out"}.']
        if errors:
            return Response(errors, status=400)
        now = clock.now()
        with transaction.atomic():
            pref, _ = GuardianNotificationPreference.all_objects.get_or_create(
                guardian=g, defaults={'organization': g.organization})
            if lang is not None:
                pref.language = lang
            if chans is not None:
                pref.preferred_channels = chans
            pref.save()
            for ch, st in (consents or {}).items():
                rec_mod.set_consent(g, ch, st, 'parent_app', now)
        record_audit(request, g.organization, 'update', ('notifications.GuardianNotificationPreference', str(pref.pk), ''),
                     extra={'fields': ','.join(k for k in ('language', 'preferred_channels', 'consents') if k in data)})
        return Response(self._payload(g))


# ------------------------------------------------------------------ ops: health and delivery log


class HealthView(HubView):
    """Is the hub able to send? Provider mode, templates, worker heartbeat, queue, recent failures.
    Never returns keys, secrets or phone numbers (only the NAMES of missing settings)."""
    permission_classes = _admin_view(IsHubAdmin)
    STALE_AFTER = dt.timedelta(minutes=5)

    def get(self, request):
        from django.conf import settings
        from ..models_hub import WorkerLock
        from .adapters import aggregator, twilio as twilio_adapter
        org = require_organization(request)
        now = clock.now()
        name = provider_name()
        out = {'enabled': engine.hub_enabled(org), 'provider': name}
        if name in ('msg91', 'twilio'):
            module = twilio_adapter if name == 'twilio' else aggregator
            out['provider_mode'] = 'sandbox' if aggregator.is_test_mode() else 'live'
            out['test_mode'] = aggregator.is_test_mode()
            out['test_numbers_configured'] = len(aggregator.whitelist())
            out['channels_ready'] = {ch: {'ready': not module.missing_config(ch),
                                          'missing_settings': module.missing_config(ch)}
                                     for ch in ('whatsapp', 'sms', 'voice')}
            if name == 'twilio':     # the signature key is the auth token; the callback URL must be known
                out['webhook_secret_configured'] = bool(getattr(settings, 'TWILIO_AUTH_TOKEN', '')
                                                        and twilio_adapter.webhook_base())
            else:
                out['webhook_secret_configured'] = bool(getattr(settings, 'MSG91_WEBHOOK_SECRET', ''))
        else:
            out['provider_mode'] = name           # console | mock: nothing real is sent
            out['test_mode'] = False
        out['templates'] = templatemap.approval_summary()
        lock = WorkerLock.objects.filter(name='process_notifications').first()
        last = lock.last_run_at if lock else None
        out['last_worker_run'] = last
        out['worker_stale'] = last is None or (now - last) > self.STALE_AFTER
        base = NotificationDelivery.all_objects.filter(organization=org)
        out['queue'] = {
            'queued': base.filter(status='queued').count(), 'held': base.filter(status='held').count(),
            'due_now': base.filter(status__in=NotificationDelivery.PENDING, scheduled_for__lte=now).count()}
        failed = base.filter(status='failed', updated_at__gte=now - dt.timedelta(hours=24))
        out['failures_24h'] = failed.count()
        out['failures_by_code'] = {r['error_code'] or 'unknown': r['n'] for r in
                                   failed.values('error_code').annotate(n=Count('id'))}
        return Response(out)


class DeliveryPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100


class DeliveriesView(HubView):
    """The school's delivery log, newest first. Filters: status, channel, event_type (400 on unknown values)."""
    permission_classes = _admin_view(IsHubAdmin)

    def get(self, request):
        org = require_organization(request)
        qs = NotificationDelivery.all_objects.filter(organization=org)
        for param, valid in (('status', {c for c, _ in NotificationDelivery.STATUS_CHOICES}),
                             ('channel', set(CHANNELS)), ('event_type', set(CATALOG))):
            value = request.query_params.get(param)
            if value:
                if value not in valid:
                    return _err(f'Unknown {param}.')
                qs = qs.filter(**{('event__event_type' if param == 'event_type' else param): value})
        qs = qs.select_related('event', 'event__student', 'guardian').order_by('-created_at', '-id')
        paginator = DeliveryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        rows = []
        for d in page:
            row = _delivery_json(d)
            st = d.event.student
            row.update({'event_id': str(d.event_id), 'event_type': d.event.event_type, 'severity': d.event.severity,
                        'student': str(d.event.student_id) if d.event.student_id else None,
                        'student_name': f'{st.first_name} {st.last_name}'.strip() if st else None,
                        'created_at': d.created_at})
            rows.append(row)
        return paginator.get_paginated_response(rows)


# ------------------------------------------------------------------ test send, webhooks


class TestSendView(HubView):
    permission_classes = _admin_view(IsHubAdmin)
    throttle_scope = 'notify_test_send'

    def post(self, request):
        org = require_organization(request)
        channel = request.data.get('channel') or 'whatsapp'
        out = engine.send_test_message(org, request.user, channel)
        if not out['ok'] and out.get('error') in ('no_phone', 'bad_channel'):
            msg = {'no_phone': 'Add your phone number to your profile first.',
                   'bad_channel': 'channel must be whatsapp, sms or voice.'}[out['error']]
            return _err(msg)
        return Response(out, status=200 if out['ok'] else 502)


class WebhookView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = 'notify_webhook'

    def post(self, request, provider):
        adapter = get_provider_for_webhook(provider)
        if adapter is None:
            return _err('Unknown provider.', status.HTTP_404_NOT_FOUND)
        if not adapter.verify_webhook(request):
            return _err('Bad signature.', status.HTTP_403_FORBIDDEN)
        updates = adapter.parse_status_webhook(request)
        applied = sum(1 for u in updates if engine.apply_status_update(u))
        reply = getattr(adapter, 'webhook_reply', lambda r: None)(request)
        if reply is not None:                       # e.g. Twilio <Gather> answer: the caller hears this TwiML
            return HttpResponse(reply, content_type='text/xml')
        return Response({'received': len(updates), 'applied': applied})
