"""
Role-based permissions: the single source of truth for who may do what.

Why this exists: several apps used to decide "admin" from Django's `is_staff`
flag, but `is_staff` was also set for teachers, self-signup admins and demo
users, so those accounts passed every "admin" check. Authorization here is
decided ONLY from `UserProfile.role`.

Roles: super_admin (platform owner) > school_admin > school_staff
(teachers / other staff) > parent, student. `driver` exists in the mobile
app and is treated as a non-admin, non-staff role here.

A user with no profile is only trusted if they are a Django superuser
(e.g. one made with `createsuperuser`); `is_staff` alone grants nothing.

Usage:

    permission_classes = [IsSchoolAdmin]                       # admins only
    permission_classes = [IsStaffOrAdmin]                      # teachers + admins
    permission_classes = [IsSchoolAdminOrReadOnly]             # anyone reads, admins write
    permission_classes = [IsStaffOrAdminOrReadOnly]            # anyone reads, staff+ write

Remember: `permission_classes` REPLACES the project default, and a
`get_permissions()` override that returns a fresh list silently drops checks
added by TenantScopedViewSetMixin / FeatureGatedViewSetMixin. Inside such an
override, set `self.permission_classes = [...]` for the action and then
`return super().get_permissions()`.
"""
from rest_framework.permissions import BasePermission, SAFE_METHODS

SUPER_ADMIN = 'super_admin'
SCHOOL_ADMIN = 'school_admin'
SCHOOL_STAFF = 'school_staff'
PARENT = 'parent'
STUDENT = 'student'
DRIVER = 'driver'
COUNSELLOR = 'counsellor'
CLERK = 'clerk'
ACCOUNTANT = 'accountant'
NURSE = 'nurse'
GROUP_ADMIN = 'group_admin'

ADMIN_ROLES = (SCHOOL_ADMIN, SUPER_ADMIN)
STAFF_ROLES = (SCHOOL_STAFF, SCHOOL_ADMIN, SUPER_ADMIN)

# Specialist roles. They are deliberately NOT in STAFF_ROLES: they get only
# the access listed here, never the teacher/staff surface.
#   counsellor -> behaviour & counselling log, read-only student directory
#   clerk      -> admissions, student records (no delete), certificates
#   accountant -> fees and payments
#   nurse      -> health records, immunisations, screenings, sick-bay
COUNSELLOR_ROLES = (COUNSELLOR, SCHOOL_ADMIN, SUPER_ADMIN)
CLERK_ROLES = (CLERK, SCHOOL_ADMIN, SUPER_ADMIN)
ACCOUNTANT_ROLES = (ACCOUNTANT, SCHOOL_ADMIN, SUPER_ADMIN)
NURSE_ROLES = (NURSE, SCHOOL_ADMIN, SUPER_ADMIN)


def get_raw_role(user):
    """The role stored on the profile (never the per-request effective role)."""
    if not user or not user.is_authenticated:
        return None
    profile = getattr(user, 'profile', None)  # RelatedObjectDoesNotExist is an AttributeError
    if profile is not None:
        return profile.role
    return SUPER_ADMIN if user.is_superuser else None


def get_group_access_for(user):
    """The GroupAccess of THIS request if `user` is the group_admin acting in a member school."""
    from tenants.context import get_group_access
    access = get_group_access()
    if access is not None and user is not None and access.user_id == getattr(user, 'pk', None):
        return access
    return None


def get_role(user):
    """The user's EFFECTIVE role, or None if anonymous / unknown.

    A group_admin acting inside a member school (TenantMiddleware validated the
    X-Org-Slug against their active membership) is a `school_admin` for that request:
    owners and viewers alike (viewers are additionally write-blocked in the middleware
    and denied clinical/pastoral data via is_group_viewer()). Everywhere else the
    group_admin keeps the `group_admin` role, which no school permission class accepts.
    """
    role = get_raw_role(user)
    if role == GROUP_ADMIN and get_group_access_for(user) is not None:
        return SCHOOL_ADMIN
    return role


def is_group_viewer(user=None):
    """True while the request's user is a read-only group viewer acting in a school."""
    from tenants.context import get_group_access
    access = get_group_access()
    if access is None or access.role != 'viewer':
        return False
    return user is None or access.user_id == getattr(user, 'pk', None)


def has_role(user, *roles):
    return get_role(user) in roles


def is_super_admin(user):
    return get_role(user) == SUPER_ADMIN


def is_school_admin(user):
    return get_role(user) in ADMIN_ROLES


def is_staff_or_admin(user):
    return get_role(user) in STAFF_ROLES


class _RolePermission(BasePermission):
    """Allow only the listed roles. Subclasses set `roles`."""
    roles = ()

    def has_permission(self, request, view):
        return get_role(request.user) in self.roles


class _RoleOrReadOnly(BasePermission):
    """Any authenticated user may read; only `write_roles` may write."""
    write_roles = ()

    def has_permission(self, request, view):
        role = get_role(request.user)
        if role is None:
            return False
        if request.method in SAFE_METHODS:
            return True
        return role in self.write_roles


class IsSuperAdmin(_RolePermission):
    message = 'Only platform administrators can do this.'
    roles = (SUPER_ADMIN,)


class IsSchoolAdmin(_RolePermission):
    """school_admin or super_admin."""
    message = 'Only school administrators can do this.'
    roles = ADMIN_ROLES


class IsStaffOrAdmin(_RolePermission):
    """school_staff (teachers), school_admin or super_admin."""
    message = 'Only school staff can do this.'
    roles = STAFF_ROLES


class IsStaffOrStudent(_RolePermission):
    """Staff/admins, or a student (the view must scope the student to their own data)."""
    message = 'Only school staff can do this.'
    roles = STAFF_ROLES + (STUDENT,)


class IsParent(_RolePermission):
    roles = (PARENT,)


class IsStudent(_RolePermission):
    roles = (STUDENT,)


class IsParentOrStudent(_RolePermission):
    roles = (PARENT, STUDENT)


class IsDriver(_RolePermission):
    roles = (DRIVER,)


class IsSchoolAdminOrReadOnly(_RoleOrReadOnly):
    message = 'Only school administrators can modify this.'
    write_roles = ADMIN_ROLES


class IsStaffOrAdminOrReadOnly(_RoleOrReadOnly):
    message = 'Only school staff can modify this.'
    write_roles = STAFF_ROLES


class IsSuperAdminOrDebug(BasePermission):
    """API docs (Swagger/ReDoc): open while DEBUG, super_admin only otherwise.
    DEBUG is read per request, not at import time."""
    message = 'API documentation is restricted to platform administrators.'

    def has_permission(self, request, view):
        from django.conf import settings
        if settings.DEBUG:
            return True
        return get_role(request.user) == SUPER_ADMIN


class IsSchoolAdminOrCounsellor(_RolePermission):
    message = 'Only school administrators and counsellors can do this.'
    roles = COUNSELLOR_ROLES


class IsSchoolAdminOrAccountant(_RolePermission):
    message = 'Only school administrators and accountants can do this.'
    roles = ACCOUNTANT_ROLES


class IsSchoolAdminOrAccountantOrReadOnly(_RoleOrReadOnly):
    """Any authenticated user may read; school admin and accountant may write."""
    write_roles = ACCOUNTANT_ROLES


class IsSchoolAdminOrNurse(_RolePermission):
    message = 'Only school administrators and nurses can do this.'
    roles = NURSE_ROLES


def can_see_medical_fields(user):
    """Medical fields on student records (e.g. blood group): admin and nurse,
    plus the existing rule that teachers/staff and parents/students (own data)
    already see them. Counsellor, clerk, accountant, driver and group viewers do not."""
    if is_group_viewer(user):
        return False
    return get_role(user) not in (COUNSELLOR, CLERK, ACCOUNTANT, DRIVER)


def can_see_private_behaviour_notes(user):
    """Private counselling notes: admin and counsellor only (never a group viewer)."""
    if is_group_viewer(user):
        return False
    return get_role(user) in COUNSELLOR_ROLES


class IsStaffAdminOrClerk(_RolePermission):
    """Teachers/staff, admins and office clerks (admissions, certificates)."""
    message = 'Only school staff can do this.'
    roles = STAFF_ROLES + (CLERK,)


class StudentDirectoryAccess(BasePermission):
    """Student viewset gate. Teachers/staff/admins as before (view decides
    admin-only actions); counsellor: read-only (list/retrieve); clerk: read plus
    create/update (no delete, no password reset, no other actions)."""
    message = 'You do not have access to student records.'

    READ = ('list', 'retrieve')
    CLERK_WRITE = ('create', 'update', 'partial_update')

    def has_permission(self, request, view):
        role = get_role(request.user)
        if role in STAFF_ROLES:
            return True
        action = getattr(view, 'action', None)
        if role == COUNSELLOR:
            return action in self.READ
        if role == CLERK:
            return action in self.READ + self.CLERK_WRITE
        return False
