"""One mass change of a field for a selection of students (class, house or bus stop): previewed, applied, undone."""
import uuid

from django.conf import settings
from django.db import models

from tenants.models import TenantScopedModel


class BulkEditJob(TenantScopedModel):
    KIND_CHOICES = [('section', 'Class and section'), ('house', 'House'), ('bus_stop', 'Bus stop')]
    STATUS_CHOICES = [('previewed', 'Previewed'), ('applied', 'Applied'), ('undone', 'Undone')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='bulk_edit_jobs')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    params = models.JSONField(default=dict, help_text='The requested change, as sent')
    student_ids = models.JSONField(default=list)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='previewed')
    # What the preview showed (for the screen); what was really changed (to restore it on undo).
    rows = models.JSONField(default=list)
    snapshot = models.JSONField(default=list, help_text='[{student_id, before, after}] of the rows that were changed')
    applied_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    restored_count = models.PositiveIntegerField(default=0)
    conflict_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)
    # A preview can be applied for an hour; an applied change can be undone for 24 hours.
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', '-created_at'])]

    def __str__(self):
        return f'{self.kind} bulk edit ({self.status})'
