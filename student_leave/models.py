"""Student leave requests: a guardian tells the school in advance, the class teacher approves."""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from academics.soft_delete import SoftDeleteFields, SoftDeleteTenantManager
from kaksha.private_files import private_upload_path
from tenants.models import TenantScopedModel

_attachment_path = private_upload_path('student_leave/attachments')


def leave_attachment_path(instance, filename):
    """Private, random file name (the client's name is never used on disk)."""
    return _attachment_path(instance, filename)


class StudentLeaveRequest(TenantScopedModel, SoftDeleteFields):
    REASON_CHOICES = [
        ('sick', 'Sick'), ('family_event', 'Family event'), ('travel', 'Travel'),
        ('religious', 'Religious'), ('other', 'Other'),
    ]
    SESSION_CHOICES = [('morning', 'Morning'), ('afternoon', 'Afternoon')]
    PENDING, APPROVED, REJECTED, CANCELLED = 'pending', 'approved', 'rejected', 'cancelled'
    STATUS_CHOICES = [
        (PENDING, 'Pending'), (APPROVED, 'Approved'), (REJECTED, 'Rejected'), (CANCELLED, 'Cancelled'),
    ]
    ACTIVE_STATUSES = (PENDING, APPROVED)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey('academics.Student', on_delete=models.CASCADE, related_name='leave_requests')
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    guardian = models.ForeignKey(
        'academics.Parent', null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
        help_text='The guardian who applied (empty when the school recorded it on their behalf)')

    from_date = models.DateField()
    to_date = models.DateField(help_text='Inclusive')
    reason_type = models.CharField(max_length=20, choices=REASON_CHOICES, default='other')
    reason = models.TextField(max_length=500, blank=True)
    attachment = models.FileField(upload_to=leave_attachment_path, null=True, blank=True)
    half_day = models.BooleanField(default=False)
    session = models.CharField(max_length=10, choices=SESSION_CHOICES, blank=True)

    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=300, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = SoftDeleteTenantManager()
    all_objects = models.Manager()

    class Meta:
        ordering = ['-created_at', 'id']
        constraints = [
            models.CheckConstraint(condition=Q(to_date__gte=F('from_date')), name='student_leave_dates_ordered'),
        ]
        indexes = [
            models.Index(fields=['organization', 'status']),
            models.Index(fields=['student', 'from_date', 'to_date']),
        ]

    def __str__(self):
        # No names, no reason text: this string ends up in the audit trail.
        return f'Student leave request {self.pk}'
