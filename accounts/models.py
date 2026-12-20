"""
Accounts App - User Management & Authentication

Uses Django's built-in User model with an extended UserProfile for role
and organization (tenant) membership.
"""

import uuid
from django.db import models
from django.contrib.auth.models import User


class UserProfile(models.Model):
    """
    Extended user profile with role-based access control and tenant
    membership. `organization` is nullable to keep the migration that
    introduces it safe (backfilled for existing users, then intended to
    be required for all non-super_admin roles going forward).
    """
    ROLE_CHOICES = [
        ('super_admin', 'Super Administrator'),
        ('school_admin', 'School Administrator'),
        ('school_staff', 'School Staff / Teacher'),
        ('counsellor', 'Counsellor'),
        ('clerk', 'Office Clerk'),
        ('accountant', 'Accountant'),
        ('nurse', 'School Nurse'),
        ('parent', 'Parent / Guardian'),
        ('student', 'Student'),
        ('group_admin', 'School Group Administrator'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='profile'
    )
    organization = models.ForeignKey(
        'tenants.Organization',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='user_profiles',
        help_text='Which school/tenant this user belongs to. Null only for platform-level super_admins and group_admins (chain owners/viewers; see tenants.GroupMembership).'
    )
    role = models.CharField(
        max_length=50,
        choices=ROLE_CHOICES,
        default='student'
    )
    is_demo = models.BooleanField(
        default=False,
        help_text='Demo/sandbox account - writes are blocked platform-wide regardless of role (see tenants.permissions.BlockDemoWrites).'
    )

    # Personal Information
    phone = models.CharField(max_length=20, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(
        max_length=10,
        choices=[
            ('male', 'Male'),
            ('female', 'Female'),
            ('other', 'Other')
        ],
        blank=True
    )

    # Address
    address = models.TextField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)

    # Profile
    avatar = models.ImageField(upload_to='users/avatars/', null=True, blank=True)
    bio = models.TextField(blank=True)

    # Role-specific fields
    # For staff/teachers
    employee_id = models.CharField(max_length=50, blank=True)
    department = models.CharField(max_length=100, blank=True)
    designation = models.CharField(max_length=100, blank=True)

    # For students
    admission_no = models.CharField(max_length=50, blank=True)
    roll_no = models.CharField(max_length=20, blank=True)

    # Security
    must_change_password = models.BooleanField(
        default=False,
        help_text='User must change password on next login'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['user__first_name', 'user__last_name']
        indexes = [
            models.Index(fields=['role']),
        ]

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} - {self.get_role_display()}"

    @property
    def full_name(self):
        return self.user.get_full_name() or self.user.username


class SavedView(models.Model):
    """A named set of list filters (a student or staff list) that one person keeps for themselves, per school."""
    SCREENS = [('students', 'Students'), ('employees', 'Staff')]
    MAX_PER_SCREEN = 20

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='saved_views')
    organization = models.ForeignKey('tenants.Organization', on_delete=models.CASCADE, related_name='+')
    screen = models.CharField(max_length=12, choices=SCREENS)
    name = models.CharField(max_length=60)
    params = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['user', 'organization', 'screen', 'name'], name='uniq_saved_view_name')]

    def __str__(self):
        return f'{self.screen}: {self.name}'


class UserFavorite(models.Model):
    """A menu item a person pinned to the top of their sidebar. ``item_id`` is the web menu's own id; the web decides
    what it means and only ever shows pins the person's role may open."""
    MAX_PER_USER = 12

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='favorites')
    organization = models.ForeignKey('tenants.Organization', on_delete=models.CASCADE, related_name='+')
    item_id = models.CharField(max_length=80)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['position', 'item_id']
        constraints = [models.UniqueConstraint(fields=['user', 'organization', 'item_id'], name='uniq_favorite_item')]

    def __str__(self):
        return self.item_id
