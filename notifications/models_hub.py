"""
Notification Hub models (Wave 1). See notifications/HUB.md.

Everything is tenant scoped (one school = one Organization). The engine runs outside
requests (cron), where the tenant manager does not filter, so engine code always uses
``all_objects`` plus an explicit ``organization`` filter.

PII rules: deliveries store only a MASKED contact snapshot, an error CODE (never a raw
provider payload) and never the rendered message text. The text is re-rendered from the
event payload at send time.
"""
import uuid
from datetime import time
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import IntegrityError, models, transaction
from django.db.models import F, Q
from django.utils import timezone

from tenants.models import TenantScopedModel

CHANNEL_CHOICES = [
    ('in_app', 'In-app'),
    ('push', 'Push'),
    ('whatsapp', 'WhatsApp'),
    ('sms', 'SMS'),
    ('voice', 'Voice call'),
]
CHANNELS = tuple(c for c, _ in CHANNEL_CHOICES)
EXTERNAL_CHANNELS = ('whatsapp', 'sms', 'voice')


def default_working_weekdays():
    return [0, 1, 2, 3, 4, 5]  # Monday .. Saturday


# ------------------------------------------------------------------ settings


class HubSettings(TenantScopedModel):
    """Per-school master switch and limits. No row (or enabled=False) = the hub is OFF
    and every feature keeps its legacy behaviour."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enabled = models.BooleanField(default=False)
    daily_cap_per_channel = models.JSONField(
        default=dict, blank=True,
        help_text='{"whatsapp": 500, "sms": 300, "voice": 50}; a missing channel has no daily cap')
    monthly_cost_cap = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text='Estimated rupees per month across paid channels; empty = no cap')
    alert_threshold_percent = models.PositiveSmallIntegerField(default=80)
    assume_consent_for_transactional = models.BooleanField(
        default=False,
        help_text='Treat guardians with no recorded consent as opted in to WhatsApp/SMS/voice '
                  '(only if the admission form collected it). STOP is always respected.')
    default_language = models.CharField(
        max_length=8, blank=True,
        help_text="'' = pick from the school's state (Hindi for the Hindi belt), then English")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['organization'], name='uniq_hub_settings_per_org')]

    def __str__(self):
        return f'Hub settings {self.organization_id} ({"on" if self.enabled else "off"})'


class SchoolHours(TenantScopedModel):
    """When the school is open (voice calls only inside) and the default message window."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    working_weekdays = models.JSONField(default=default_working_weekdays, help_text='0=Monday .. 6=Sunday')
    open_time = models.TimeField(default=time(8, 0))
    close_time = models.TimeField(default=time(15, 0))
    timezone = models.CharField(max_length=64, default='Asia/Kolkata')
    closed_dates = models.JSONField(default=list, blank=True, help_text='ISO dates the school is closed (holidays)')
    message_window_start = models.TimeField(default=time(7, 0))
    message_window_end = models.TimeField(default=time(21, 0))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = 'School hours'
        constraints = [models.UniqueConstraint(fields=['organization'], name='uniq_school_hours_per_org')]


class NotificationPolicy(TenantScopedModel):
    """A school's override of one event type. No row = platform defaults."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_type = models.CharField(max_length=50)
    severity_override = models.PositiveSmallIntegerField(null=True, blank=True)
    ladder = models.JSONField(
        null=True, blank=True,
        help_text='[{"channels": [...], "wait_seconds": 0, "require_ack": false}]; null = default ladder')
    enabled = models.BooleanField(default=True)
    calls_allowed = models.BooleanField(default=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['organization', 'event_type'], name='uniq_hub_policy')]


# ------------------------------------------------------------------ consent / preferences


class ChannelConsent(TenantScopedModel):
    STATUS_CHOICES = [('opted_in', 'Opted in'), ('opted_out', 'Opted out'), ('unknown', 'Unknown')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    guardian = models.ForeignKey('academics.Parent', on_delete=models.CASCADE, related_name='channel_consents')
    channel = models.CharField(max_length=10, choices=CHANNEL_CHOICES)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='unknown')
    source = models.CharField(max_length=30, blank=True, help_text='admission, whatsapp_stop, parent_app, admin, import')
    opted_in_at = models.DateTimeField(null=True, blank=True)
    opted_out_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['guardian', 'channel'], name='uniq_consent_guardian_channel')]


class GuardianNotificationPreference(TenantScopedModel):
    """A guardian's own choices (language, channels). Keyed by guardian record or by login."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    guardian = models.ForeignKey('academics.Parent', null=True, blank=True, on_delete=models.CASCADE,
                                 related_name='hub_preferences')
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE, related_name='hub_preferences')
    language = models.CharField(max_length=8, blank=True, help_text="'en', 'hi', ... ; '' = school default")
    preferred_channels = models.JSONField(
        default=list, blank=True,
        help_text='Empty = all. Applies to severity 1-3 only; important alerts ignore it (consent still applies)')
    quiet_start = models.TimeField(null=True, blank=True)
    quiet_end = models.TimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['guardian'], condition=Q(guardian__isnull=False),
                                    name='uniq_hub_pref_guardian'),
            models.UniqueConstraint(fields=['user'], condition=Q(user__isnull=False), name='uniq_hub_pref_user'),
        ]


# ------------------------------------------------------------------ events and deliveries


class NotificationEvent(TenantScopedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_type = models.CharField(max_length=50)
    severity = models.PositiveSmallIntegerField(default=1)
    student = models.ForeignKey('academics.Student', null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='notification_events')
    subject_key = models.CharField(max_length=120, blank=True)
    payload = models.JSONField(default=dict, blank=True)
    source = models.CharField(max_length=50, blank=True)
    ladder = models.JSONField(default=list, blank=True, help_text='Ladder in force when the event was published')
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_via = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['organization', 'event_type', 'student', 'created_at']),
            models.Index(fields=['student', 'created_at']),
        ]

    def __str__(self):
        return f'{self.event_type} s{self.severity}'


class NotificationDelivery(TenantScopedModel):
    STATUS_CHOICES = [
        ('queued', 'Queued'), ('sent', 'Sent'), ('delivered', 'Delivered'), ('read', 'Read'),
        ('failed', 'Failed'), ('skipped', 'Skipped'), ('held', 'Held'), ('acknowledged', 'Acknowledged'),
    ]
    SETTLED = ('sent', 'delivered', 'read', 'failed', 'skipped', 'acknowledged')
    PENDING = ('queued', 'held')

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(NotificationEvent, on_delete=models.CASCADE, related_name='deliveries')
    recipient = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name='hub_deliveries')
    guardian = models.ForeignKey('academics.Parent', null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='hub_deliveries')
    contact_masked = models.CharField(max_length=60, blank=True, help_text='e.g. ******3210; never the full number')
    channel = models.CharField(max_length=10, choices=CHANNEL_CHOICES)
    language = models.CharField(max_length=8, default='en')
    template_key = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=14, choices=STATUS_CHOICES, default='queued')
    provider = models.CharField(max_length=30, blank=True)
    provider_message_id = models.CharField(max_length=120, blank=True)
    error_code = models.CharField(max_length=40, blank=True)
    cost_estimate = models.DecimalField(max_digits=10, decimal_places=4, default=Decimal('0'))
    scheduled_for = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    escalate_after = models.DateTimeField(null=True, blank=True)
    escalated_at = models.DateTimeField(null=True, blank=True)
    escalated_from = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name='escalations')
    attempt = models.PositiveSmallIntegerField(default=1)
    ladder_step = models.PositiveSmallIntegerField(default=0)
    send_attempts = models.PositiveSmallIntegerField(default=0)
    usage_units = models.PositiveIntegerField(
        default=0, help_text='Units already recorded in the UsageLedger for this delivery '
                             '(1 per message; voice = whole minutes, trued up from the call receipt)')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at']
        indexes = [
            models.Index(fields=['status', 'scheduled_for']),
            models.Index(fields=['escalate_after', 'escalated_at']),
            models.Index(fields=['provider', 'provider_message_id']),
            models.Index(fields=['organization', 'channel', 'sent_at']),
        ]

    def __str__(self):
        return f'{self.channel}:{self.status}'

    @property
    def recipient_key(self):
        """Who this delivery lineage belongs to (a guardian, else a login)."""
        return ('g', self.guardian_id) if self.guardian_id else ('u', self.recipient_id)


class CallTask(TenantScopedModel):
    STATUS_CHOICES = [('open', 'Open'), ('in_progress', 'In progress'), ('done', 'Done'), ('cancelled', 'Cancelled')]
    OUTCOME_CHOICES = [
        ('reached', 'Reached the guardian'), ('no_answer', 'No answer'), ('wrong_number', 'Wrong number'),
        ('promised_to_pay', 'Promised to pay'), ('other', 'Other'),
        ('unreachable', 'Could not reach (older entries)'),      # before the five outcomes were stored separately
    ]
    UNREACHED_OUTCOMES = ('no_answer', 'wrong_number', 'unreachable')   # these move the task up its ladder
    ROLE_CHOICES = [('fee_desk', 'Fee desk'), ('class_teacher', 'Class teacher'), ('principal', 'Principal')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey('academics.Student', null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='call_tasks')
    event = models.ForeignKey(NotificationEvent, null=True, blank=True, on_delete=models.CASCADE,
                              related_name='call_tasks')
    delivery = models.ForeignKey(NotificationDelivery, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name='call_tasks')
    assigned_to = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='hub_call_tasks')
    assigned_role = models.CharField(max_length=20, choices=ROLE_CHOICES, blank=True)
    reason = models.CharField(max_length=255, blank=True)
    guardian_name = models.CharField(max_length=200, blank=True)
    guardian_phone = models.CharField(max_length=20, blank=True)
    contacts = models.JSONField(default=list, blank=True, help_text='[{name, phone, relation}] in call order')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='open')
    due_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    outcome = models.CharField(max_length=20, choices=OUTCOME_CHOICES, blank=True)
    completed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    completed_at = models.DateTimeField(null=True, blank=True)
    ladder_step = models.PositiveSmallIntegerField(default=0)
    escalate_after = models.DateTimeField(null=True, blank=True)
    escalated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['due_at', 'created_at']
        indexes = [models.Index(fields=['organization', 'status']), models.Index(fields=['event', 'ladder_step'])]


# ------------------------------------------------------------------ usage ledger (read by the pricing engine)


class UsageLedger(TenantScopedModel):
    """CONTRACT with the pricing engine: one row per (organization, period, channel, event_type).
    It reads ``organization``, ``period`` ('YYYY-MM'), ``channel``, ``count`` and ``est_cost``
    (sum over event_type). ``event_type`` is '' for usage not tied to an event (test sends)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    period = models.CharField(max_length=7)
    channel = models.CharField(max_length=10, choices=CHANNEL_CHOICES)
    event_type = models.CharField(max_length=50, blank=True, default='')
    count = models.BigIntegerField(default=0)
    est_cost = models.DecimalField(max_digits=14, decimal_places=4, default=Decimal('0'))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['organization', 'period', 'channel', 'event_type'], name='uniq_usage_ledger_row')]
        indexes = [models.Index(fields=['organization', 'period'])]


def usage_period(when=None, tz_name='Asia/Kolkata'):
    from zoneinfo import ZoneInfo
    when = when or timezone.now()
    try:
        return timezone.localtime(when, ZoneInfo(tz_name)).strftime('%Y-%m')
    except Exception:
        return when.strftime('%Y-%m')


def record_usage(organization, channel, event_type=None, cost=0, count=1, when=None, tz_name='Asia/Kolkata'):
    """Add ``count`` messages and ``cost`` rupees to this month's ledger row, atomically.

    The increment is a single UPDATE with F() expressions, so concurrent workers never lose
    an update; the first writer of a month creates the row (a lost creation race falls back
    to the UPDATE)."""
    org_id = getattr(organization, 'pk', organization)
    period = usage_period(when, tz_name)
    event_type = event_type or ''
    cost = Decimal(str(cost or 0))
    rows = UsageLedger.all_objects.filter(
        organization_id=org_id, period=period, channel=channel, event_type=event_type)
    with transaction.atomic():
        if rows.update(count=F('count') + count, est_cost=F('est_cost') + cost):
            return
        try:
            with transaction.atomic():
                UsageLedger.all_objects.create(
                    organization_id=org_id, period=period, channel=channel, event_type=event_type,
                    count=count, est_cost=cost)
            return
        except IntegrityError:
            pass
        rows.update(count=F('count') + count, est_cost=F('est_cost') + cost)


# ------------------------------------------------------------------ worker lock


class WorkerLock(models.Model):
    """One row per named worker; acquired with a compare-and-set UPDATE (portable: SQLite,
    MySQL and Postgres alike, no SELECT ... FOR UPDATE needed)."""
    name = models.CharField(max_length=40, unique=True)
    locked_until = models.DateTimeField(null=True, blank=True)
    holder = models.CharField(max_length=80, blank=True)
    last_run_at = models.DateTimeField(null=True, blank=True, help_text='When the worker last finished a pass')


# ------------------------------------------------------------------ provider template map (platform level)


class MessageTemplateMap(models.Model):
    """Which provider-approved template carries (event, channel, language).

    PLATFORM level, not per school: one Kaksha WhatsApp number / DLT entity serves every school, and the
    school name is variable #1 of every template. ``variables`` is the ordered list of variable names
    ({{1}} = variables[0] = 'school'); ``body`` is the exact provider text with {{1}}.. placeholders
    (for voice: the text-to-speech script). External channels only send through an ``approved`` row.
    """
    CHANNEL_CHOICES = [('whatsapp', 'WhatsApp'), ('sms', 'SMS'), ('voice', 'Voice call')]
    STATUS_CHOICES = [('draft', 'Draft'), ('submitted', 'Submitted'), ('approved', 'Approved'),
                      ('rejected', 'Rejected')]
    CATEGORY_CHOICES = [('utility', 'Utility'), ('authentication', 'Authentication')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_type = models.CharField(max_length=50)
    channel = models.CharField(max_length=10, choices=CHANNEL_CHOICES)
    language = models.CharField(max_length=8)
    provider_template_name = models.CharField(max_length=120, blank=True,
                                              help_text='WhatsApp template name / SMS template label at the aggregator')
    provider_template_id = models.CharField(max_length=120, blank=True,
                                            help_text='Aggregator template id (MSG91 template_id / Meta id)')
    dlt_template_id = models.CharField(max_length=60, blank=True, help_text='TRAI DLT content template id (SMS, voice)')
    approval_status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='draft')
    variables = models.JSONField(default=list, blank=True, help_text="Ordered names; {{1}} = first, always 'school'")
    body = models.TextField(blank=True, help_text='Provider text with {{1}}.. placeholders (voice: the TTS script)')
    category = models.CharField(max_length=15, choices=CATEGORY_CHOICES, default='utility')
    notes = models.TextField(blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['event_type', 'channel', 'language']
        constraints = [models.UniqueConstraint(fields=['event_type', 'channel', 'language'],
                                               name='uniq_template_map_row')]
        indexes = [models.Index(fields=['approval_status'])]

    def __str__(self):
        return f'{self.event_type}/{self.channel}/{self.language} [{self.approval_status}]'
