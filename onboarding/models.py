"""One onboarding import (upload -> validate -> chunked commit), scoped to a school."""
import uuid

from django.conf import settings
from django.db import models

from tenants.models import TenantScopedModel


class OnboardingRun(TenantScopedModel):
    STATUS_CHOICES = [
        ('uploaded', 'Uploaded'),
        ('validated', 'Validated'),
        ('committing', 'Committing'),
        ('done', 'Done'),
        ('failed', 'Failed'),
        ('cancelled', 'Cancelled'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='onboarding_runs')
    filename = models.CharField(max_length=255)
    # Dataset chosen at upload (needed for a CSV, which has no sheet names); '' = detect from the file.
    dataset = models.CharField(max_length=60, blank=True, default='')
    file_type = models.CharField(max_length=10)
    file_sha256 = models.CharField(max_length=64, blank=True)
    # Raw upload: needed to resume the chunked commit; cleared when the run ends (done / cancelled).
    file_data = models.BinaryField(null=True, blank=True, editable=False)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='validated')
    valid_only = models.BooleanField(default=False)

    # Validation result. summary = {'datasets': {key: counts}, 'totals': {...}, 'order': [keys],
    #   'sheet_errors': {key: msg}, 'ignored_columns': {key: [..]}, 'warnings': [..]}
    summary = models.JSONField(default=dict, blank=True)
    # {key: [row dict]} row = {'row','action','errors','warnings','data','commit','message'}
    row_results = models.JSONField(default=dict, blank=True)
    # Commit progress per dataset {key: {created, updated, unchanged, failed, skipped}}
    commit_summary = models.JSONField(default=dict, blank=True)

    total_rows = models.PositiveIntegerField(default=0)          # rows in the commit work list
    next_offset = models.PositiveIntegerField(default=0)         # rows [0, next_offset) are done
    last_chunk_at = models.DateTimeField(null=True, blank=True)
    chunk_started_at = models.DateTimeField(null=True, blank=True)
    error_message = models.CharField(max_length=500, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', '-created_at'])]

    def __str__(self):
        return f'{self.filename} ({self.status})'
