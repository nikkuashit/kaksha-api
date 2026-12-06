"""Audit record for bulk student/parent imports (Excel / CSV)."""
import uuid

from django.conf import settings
from django.db import models

from tenants.models import TenantScopedModel


class StudentImportJob(TenantScopedModel):
    """One preview or commit of an import file, scoped to a school."""
    STATUS_CHOICES = [
        ('previewed', 'Previewed'),
        ('committing', 'Committing'),
        ('completed', 'Completed'),
        ('dry_run', 'Dry run'),
        ('failed', 'Failed'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='student_import_jobs',
    )
    filename = models.CharField(max_length=255)
    file_type = models.CharField(max_length=10)
    file_sha256 = models.CharField(max_length=64, blank=True)
    # Raw upload, kept only between preview and commit (cleared afterwards).
    file_data = models.BinaryField(null=True, blank=True, editable=False)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='previewed')
    update_existing = models.BooleanField(default=False)
    dry_run = models.BooleanField(default=False)

    total_rows = models.PositiveIntegerField(default=0)
    valid_rows = models.PositiveIntegerField(default=0)
    error_rows = models.PositiveIntegerField(default=0)
    warning_rows = models.PositiveIntegerField(default=0)
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    parents_created = models.PositiveIntegerField(default=0)
    parents_linked = models.PositiveIntegerField(default=0)
    # Chunked commit progress: rows [0, next_offset) of the file are done.
    next_offset = models.PositiveIntegerField(default=0)
    last_chunk_at = models.DateTimeField(null=True, blank=True)
    chunk_started_at = models.DateTimeField(null=True, blank=True)  # set while a chunk is running
    error_message = models.CharField(max_length=500, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['organization', '-created_at'])]

    def __str__(self):
        return f'{self.filename} ({self.status})'
