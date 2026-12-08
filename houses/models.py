"""House system: houses, student membership, a points ledger and house events."""
import uuid

from django.core.validators import RegexValidator
from django.db import models

from tenants.models import TenantScopedModel

hex_colour = RegexValidator(r'^#[0-9a-fA-F]{6}$', 'Use a hex colour like #dc2626.')


class House(TenantScopedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=60)
    colour = models.CharField(max_length=7, default='#dc2626', validators=[hex_colour])
    motto = models.CharField(max_length=200, blank=True)
    house_master = models.ForeignKey(
        'hr.EmployeeProfile', on_delete=models.SET_NULL, null=True, blank=True, related_name='houses_mastered')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        constraints = [
            # Unique among active houses only, so a deactivated house frees its name.
            models.UniqueConstraint(fields=['organization', 'name'], condition=models.Q(is_active=True),
                                    name='uniq_active_house_name_per_org'),
        ]

    def __str__(self):
        return self.name


class StudentHouse(TenantScopedModel):
    """A student's house (at most one)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.OneToOneField('academics.Student', on_delete=models.CASCADE, related_name='house_membership')
    house = models.ForeignKey(House, on_delete=models.CASCADE, related_name='members')
    assigned_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-assigned_at', 'id']

    def __str__(self):
        return f"{self.student_id} -> {self.house_id}"


class HouseEvent(TenantScopedModel):
    TYPE_CHOICES = [('sports', 'Sports'), ('cultural', 'Cultural'), ('academic', 'Academic'), ('other', 'Other')]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150)
    event_type = models.CharField(max_length=12, choices=TYPE_CHOICES, default='sports')
    date = models.DateField()
    venue = models.CharField(max_length=150, blank=True)
    description = models.TextField(blank=True)
    points_scheme = models.JSONField(
        default=dict, blank=True,
        help_text='House points by result position, e.g. {"1": 10, "2": 6, "3": 3}')
    participation_points = models.IntegerField(default=0, help_text="Points for a participant without a placed position")
    results_published = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', 'name']

    def __str__(self):
        return self.name


class EventEntry(models.Model):
    """A participant in an event and (once known) the position they achieved."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(HouseEvent, on_delete=models.CASCADE, related_name='entries')
    student = models.ForeignKey('academics.Student', on_delete=models.CASCADE, related_name='event_entries')
    position = models.PositiveSmallIntegerField(null=True, blank=True)
    remarks = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['position', 'student__first_name']
        constraints = [models.UniqueConstraint(fields=['event', 'student'], name='uniq_event_entry')]


class HousePointEntry(TenantScopedModel):
    """Points ledger. Negative points are allowed (penalties)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    house = models.ForeignKey(House, on_delete=models.CASCADE, related_name='point_entries')
    points = models.IntegerField()
    reason = models.CharField(max_length=255)
    date = models.DateField()
    event = models.ForeignKey(HouseEvent, on_delete=models.CASCADE, null=True, blank=True, related_name='point_entries')
    student = models.ForeignKey(
        'academics.Student', on_delete=models.SET_NULL, null=True, blank=True, related_name='house_point_entries')
    awarded_by = models.ForeignKey(
        'accounts.UserProfile', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-created_at']
        indexes = [models.Index(fields=['house', 'date'])]

    def __str__(self):
        return f"{self.house_id}: {self.points:+d} ({self.reason})"
