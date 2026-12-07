"""
Guardian-safety and student-alert support.

* `StudentAlert`: custom, per-student alerts (gifted, scholarship, athlete, 504-style note).
* Helpers that decide whether a guardian relationship currently gives a parent access to
  a child. EVERY parent-scoped query must go through `parent_links_q` /
  `students_of_parent_profile` (or add the same conditions) so an end-dated relationship,
  a revoked portal_access, a deleted child or a deleted parent record never leaks data.
"""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from tenants.models import TenantScopedModel


class StudentAlert(TenantScopedModel):
    TYPE_CHOICES = [('custom', 'Custom')]
    SEVERITY_CHOICES = [('info', 'Info'), ('warning', 'Warning'), ('critical', 'Critical')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey('academics.Student', on_delete=models.CASCADE, related_name='alerts')
    type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='custom')
    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default='info')
    title = models.CharField(max_length=120)
    detail = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    active = models.BooleanField(default=True)
    starts_on = models.DateField(null=True, blank=True)
    ends_on = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['student', 'active'])]

    def __str__(self):
        return f'{self.title} ({self.student_id})'

    def is_current(self, today=None):
        today = today or timezone.localdate()
        if not self.active:
            return False
        if self.starts_on and self.starts_on > today:
            return False
        if self.ends_on and self.ends_on < today:
            return False
        return True


def relationship_active_q(prefix='', today=None):
    """Q for StudentParent rows that are not end-dated (ended on/before today)."""
    today = today or timezone.localdate()
    return Q(**{f'{prefix}end_date__isnull': True}) | Q(**{f'{prefix}end_date__gt': today})


def parent_links_q(profile, today=None):
    """
    StudentParent queryset of the links through which this parent LOGIN may see children:
    not end-dated, portal_access on, child and parent record not deleted.
    """
    from .models import StudentParent
    return StudentParent.objects.filter(
        relationship_active_q(today=today),
        parent__user_profile=profile, portal_access=True,
        parent__deleted_at__isnull=True, student__deleted_at__isnull=True,
    )


def students_of_parent_profile(profile, today=None):
    """Students (not deleted) a parent login may currently see."""
    from .models import Student
    if profile is None:
        return Student.all_objects.none()
    return Student.all_objects.filter(
        pk__in=parent_links_q(profile, today).values('student_id'), deleted_at__isnull=True,
    )


def restriction_is_active(link, today=None):
    today = today or timezone.localdate()
    if not (link.restriction_note or '').strip():
        return False
    return not (link.restriction_expires_on and link.restriction_expires_on < today)
