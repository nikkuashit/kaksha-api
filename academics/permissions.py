"""
Permissions for the academics app.

Kept as thin aliases of the role-based classes in accounts.permissions so
existing imports keep working. Authorization is decided from
UserProfile.role, never from Django's is_staff flag.
"""
from accounts.permissions import IsStaffOrAdmin, IsSchoolAdmin  # noqa: F401

# "admin or staff" historically meant any teacher/staff member or admin.
IsAdminOrStaff = IsStaffOrAdmin
