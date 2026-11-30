"""
Permissions for the library app.

Role-based (see accounts.permissions). Authorization is decided from
UserProfile.role, never from Django's is_staff flag.
"""
from rest_framework import permissions

from accounts.permissions import (
    IsStaffOrAdmin,
    IsStaffOrAdminOrReadOnly,
    get_role,
    STAFF_ROLES,
)

IsAdminOrStaffOrReadOnly = IsStaffOrAdminOrReadOnly   # reads need a login; writes need staff/admin
IsLibrarianOrAdmin = IsStaffOrAdmin                   # staff (teachers/librarians) and admins


class CanViewOwnLibraryRecords(permissions.BasePermission):
    """
    Permission to allow users to view their own library records.
    """

    def has_permission(self, request, view):
        return request.user and request.user.is_authenticated

    def has_object_permission(self, request, view, obj):
        # Staff roles can view all
        if get_role(request.user) in STAFF_ROLES:
            return True

        # Users can view their own records
        if hasattr(obj, "borrower"):
            return obj.borrower == request.user
        elif hasattr(obj, "user"):
            return obj.user == request.user

        return False
