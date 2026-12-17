import uuid

from django.conf import settings
from django.db import models

ROLE_CHOICES = [
    ('owner', 'Owner'), ('sales', 'Sales and marketing'), ('accounts', 'Accounts'), ('support', 'Support'),
    ('analyst', 'Analyst (read-only)'),
]


class PlatformMember(models.Model):
    """A member of the Kaksha company team (sales, accounts, support...). Deliberately NOT a school user: it has no
    UserProfile and no school, so none of the school screens or data open for it. The platform OWNER is the Django
    super admin (UserProfile role super_admin or a superuser) and needs no row here.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='platform_member')
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)
    is_active = models.BooleanField(default=True)
    must_change_password = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['user__first_name', 'user__username']

    def __str__(self):
        return f'{self.user.get_username()} ({self.role})'


class PlatformSetting(models.Model):
    """A switch the owner flips in the company console instead of editing server environment variables.
    A row, when present, wins over the matching environment setting; delete the row to fall back to it."""
    key = models.CharField(max_length=60, primary_key=True)
    value = models.JSONField(default=dict, blank=True)
    updated_by = models.CharField(max_length=150, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.key
