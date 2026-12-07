"""
Soft-delete plumbing shared by academics (Student, Parent, StudentMark) and hr
(EmployeeProfile).

Rows are never removed through the API: DELETE stamps `deleted_at` / `deleted_by`.
The default manager (`objects`) hides deleted rows, so every list, detail, search and
parent-scoped query written against it stays clean. `all_objects` is the unfiltered
escape hatch (Django admin, restore, uniqueness checks, signals, management commands).
Forward relations (fee.student, mark.student) use Django's base manager, so history
rows keep resolving their deleted student.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.response import Response

from tenants.models import TenantScopedManager


class SoftDeleteTenantManager(TenantScopedManager):
    """Tenant-scoped manager that hides soft-deleted rows."""

    def get_queryset(self):
        return super().get_queryset().filter(deleted_at__isnull=True)


class SoftDeleteManager(models.Manager):
    """Plain manager that hides soft-deleted rows."""

    def get_queryset(self):
        return super().get_queryset().filter(deleted_at__isnull=True)


class SoftDeleteFields(models.Model):
    """Abstract fields + helpers. Concrete models declare their own managers."""
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )

    class Meta:
        abstract = True

    @property
    def is_deleted(self):
        return self.deleted_at is not None

    def soft_delete(self, user=None):
        self.deleted_at = timezone.now()
        self.deleted_by = user if getattr(user, 'pk', None) else None
        self.save(update_fields=['deleted_at', 'deleted_by'])

    def restore(self):
        self.deleted_at = None
        self.deleted_by = None
        self.save(update_fields=['deleted_at', 'deleted_by'])


# --- audit hook (agent contract: tenants/audit.py may not exist in every checkout) -----------
try:  # pragma: no cover - exercised implicitly
    from tenants.audit import record_audit
except ImportError:  # pragma: no cover
    def record_audit(request_or_user, organization, action, obj, before=None, after=None, extra=None):
        return None


def soft_delete_instance(request, obj, label):
    """Stamp deleted_at/by on `obj` and write the audit row. Idempotent."""
    if obj.deleted_at is None:
        obj.soft_delete(request.user)
        record_audit(request, getattr(obj, 'organization', None) or getattr(request, 'organization', None),
                     'delete', obj, extra={'soft_delete': True, 'kind': label})
    return obj


def restore_instance(request, obj, label):
    if obj.deleted_at is not None:
        obj.restore()
        record_audit(request, getattr(obj, 'organization', None) or getattr(request, 'organization', None),
                     'restore', obj, extra={'kind': label})
    return obj


_TRUE = ('1', 'true', 'True', 'yes')


def deleted_mode(request, action=None):
    """
    None -> normal (hide deleted); 'all' -> include deleted; 'only' -> deleted rows only.
    `restore` always needs to see deleted rows. Only school admins may ask for deleted rows
    via `?include_deleted=1` / `?only_deleted=1`; for anyone else the flags are ignored.
    """
    from accounts.permissions import is_school_admin
    if action == 'restore':
        return 'all'
    if not is_school_admin(request.user):
        return None
    params = request.query_params
    if params.get('only_deleted') in _TRUE:
        return 'only'
    if params.get('include_deleted') in _TRUE:
        return 'all'
    return None


class SoftDeleteActionsMixin:
    """
    ViewSet mixin: DELETE soft-deletes (204) and POST <id>/restore/ undoes it.
    Put it BEFORE the tenant mixin. The viewset's get_queryset must honour `deleted_mode`
    and its get_permissions must make `restore` school-admin only.
    """
    soft_delete_label = 'record'

    def perform_destroy(self, instance):
        soft_delete_instance(self.request, instance, self.soft_delete_label)

    @action(detail=True, methods=['post'], url_path='restore')
    def restore(self, request, pk=None):
        obj = self.get_object()
        restore_instance(request, obj, self.soft_delete_label)
        return Response(self.get_serializer(obj).data)

