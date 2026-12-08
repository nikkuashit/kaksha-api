"""
Request-scoped "current organization" context.

Set by TenantMiddleware for the duration of a request; read by
TenantScopedManager so existing `Model.objects.all()`/`.filter(...)` calls
in ViewSets are automatically tenant-scoped without needing to touch every
get_queryset() individually.
"""
import contextvars

_current_organization_id = contextvars.ContextVar('current_organization_id', default=None)


def get_current_organization_id():
    return _current_organization_id.get()


def set_current_organization_id(organization_id):
    return _current_organization_id.set(organization_id)


def reset_current_organization_id(token):
    _current_organization_id.reset(token)


# --- group (chain) access ---------------------------------------------------
# Set by TenantMiddleware when a group_admin acts inside a member school (X-Org-Slug of a
# school in one of their groups). accounts.permissions.get_role reads it, so every permission
# class sees the group admin as `school_admin` (owner) for that request only.
from collections import namedtuple

GroupAccess = namedtuple('GroupAccess', 'user_id organization_id group_id role')

_group_access = contextvars.ContextVar('group_access', default=None)


def get_group_access():
    return _group_access.get()


def set_group_access(access):
    return _group_access.set(access)


def reset_group_access(token):
    _group_access.reset(token)
