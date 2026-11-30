"""
Permissions for the transport app.

Role-based (see accounts.permissions); Django's is_staff is never consulted.

    IsAdminOrStaffOrReadOnly   any logged-in user reads, staff/admin write (kept for imports)
    IsDriverOrStaffOrAdmin     drivers (mobile app) plus staff and admins
"""
from rest_framework.permissions import BasePermission

from accounts.permissions import (
    IsStaffOrAdminOrReadOnly,
    get_role,
    DRIVER,
    STAFF_ROLES,
)

IsAdminOrStaffOrReadOnly = IsStaffOrAdminOrReadOnly


class IsDriverOrStaffOrAdmin(BasePermission):
    message = 'Only drivers and school staff can do this.'

    def has_permission(self, request, view):
        return get_role(request.user) in (DRIVER,) + STAFF_ROLES
