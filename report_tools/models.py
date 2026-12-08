"""Models for the absentee report settings, custom lists, the report queue and system banners."""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from kaksha.private_files import private_upload_path
from tenants.models import TenantScopedModel

JOB_RETENTION_DAYS = 7
_job_path = private_upload_path('report_jobs')


def report_job_path(instance, filename):
    """Private storage path (served only through signed /files/ URLs)."""
    return _job_path(instance, filename)


class AbsenceReportSettings(TenantScopedModel):
    """One row per school: when is a student 'chronically absent'."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    chronic_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('10.00'),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text='Chronic when absent on at least this % of marked days (0 turns this rule off)')
    chronic_days = models.PositiveIntegerField(
        default=15, help_text='...or absent on at least this many days (0 turns this rule off)')
    min_marked_days = models.PositiveIntegerField(
        default=5, help_text='Students with fewer marked days than this are never flagged (too little data)')
    lookback_days = models.PositiveIntegerField(
        default=30, help_text='Window used by the Today banner and the student page flag')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['organization'], name='uniq_absence_settings_per_org')]

    def __str__(self):
        return f'Absence settings ({self.organization_id})'


class SavedList(TenantScopedModel):
    """A saved custom-list definition (entity + whitelisted columns + whitelisted filters)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='saved_lists')
    name = models.CharField(max_length=120)
    entity = models.CharField(max_length=30)
    columns = models.JSONField(default=list)
    filters = models.JSONField(default=dict, blank=True)
    is_shared = models.BooleanField(default=False, help_text='Visible to every user allowed to use this entity')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class ReportJob(TenantScopedModel):
    """A queued/finished export. Run inline when small, else by `manage.py process_report_jobs`."""
    QUEUED, RUNNING, DONE, FAILED = 'queued', 'running', 'done', 'failed'
    STATUS_CHOICES = [(QUEUED, 'Queued'), (RUNNING, 'Running'), (DONE, 'Done'), (FAILED, 'Failed')]
    KIND_CUSTOM_LIST, KIND_ABSENTEE = 'custom_list', 'absentee'
    KIND_CHOICES = [(KIND_CUSTOM_LIST, 'Custom list'), (KIND_ABSENTEE, 'Absentee report')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='report_jobs')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    title = models.CharField(max_length=200, blank=True)
    params = models.JSONField(default=dict, help_text='Validated definition / filters; never raw field names')
    file_format = models.CharField(max_length=10, default='csv')
    watermark = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=QUEUED, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=500, blank=True)
    # Set when a group_admin queued the job while acting inside a member school (organization = that school):
    # the background worker re-creates that context, otherwise the requester would just be a `group_admin`.
    acting_group = models.ForeignKey('tenants.SchoolGroup', null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')
    acting_group_role = models.CharField(max_length=20, blank=True, default='')
    row_count = models.PositiveIntegerField(null=True, blank=True)
    file = models.FileField(upload_to=report_job_path, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['status', 'created_at'])]

    def __str__(self):
        return f'{self.kind} {self.status}'

    @property
    def is_expired(self):
        return bool(self.expires_at and self.expires_at <= timezone.now())

    def set_expiry(self):
        self.expires_at = timezone.now() + timedelta(days=JOB_RETENTION_DAYS)


class SystemBanner(models.Model):
    """A notice shown at the top of every layout. organization NULL = platform-wide (super_admin only)."""
    INFO, WARNING, CRITICAL = 'info', 'warning', 'critical'
    LEVEL_CHOICES = [(INFO, 'Info'), (WARNING, 'Warning'), (CRITICAL, 'Critical')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        'tenants.Organization', on_delete=models.CASCADE, null=True, blank=True, related_name='system_banners')
    message = models.CharField(max_length=500)
    level = models.CharField(max_length=10, choices=LEVEL_CHOICES, default=INFO)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    audience_roles = models.JSONField(default=list, blank=True, help_text='Empty = everyone')
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'[{self.level}] {self.message[:40]}'
