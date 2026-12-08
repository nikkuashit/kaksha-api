"""
Behaviour & counselling log (PRD gap #4).

One typed entry per event, per student. Sensitive: counselling and discipline
records about children.

Visibility, enforced in conduct/access.py and the serializers (never by the
queryset alone):

* admin, counsellor : every entry, including `private_notes`.
* teacher (staff)   : entries for students they teach, except counsellor
                      entries; never `private_notes`. May edit/delete only
                      entries they wrote.
* parent            : only entries with `visible_to_parents=True`, only for
                      their own linked child, read-only, no `private_notes`.
* everyone else     : nothing.

Rows are soft-deleted (`deleted_at`), every write and every read of a
counsellor entry is audit-logged (field NAMES only, never the text).
"""
import uuid

from django.conf import settings
from django.db import models

from academics.soft_delete import SoftDeleteFields, SoftDeleteTenantManager
from tenants.models import TenantScopedModel

ENTRY_TYPES = [
    ('discipline', 'Discipline'),
    ('counsellor', 'Counsellor session'),
    ('parent_contact', 'Parent contact'),
    ('achievement', 'Achievement'),
    ('other', 'Other'),
]
SEVERITIES = [('low', 'Low'), ('medium', 'Medium'), ('high', 'High')]


class BehaviourEntry(TenantScopedModel, SoftDeleteFields):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(
        'academics.Student', on_delete=models.CASCADE, related_name='behaviour_entries')
    entry_type = models.CharField(max_length=20, choices=ENTRY_TYPES)
    severity = models.CharField(max_length=10, choices=SEVERITIES, blank=True)
    occurred_on = models.DateField()
    title = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    follow_up = models.TextField(blank=True)
    follow_up_date = models.DateField(null=True, blank=True)
    follow_up_done = models.BooleanField(default=False)
    visible_to_parents = models.BooleanField(default=False)
    # Internal counselling notes: admin and counsellor only, never shared.
    private_notes = models.TextField(blank=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = SoftDeleteTenantManager()
    all_objects = models.Manager()

    class Meta:
        ordering = ['-occurred_on', '-created_at']
        verbose_name_plural = 'Behaviour entries'
        indexes = [
            models.Index(fields=['organization', 'student', 'occurred_on']),
            models.Index(fields=['organization', 'entry_type']),
        ]

    def __str__(self):
        return f'Behaviour entry {self.id}'  # no personal data in strings/logs
