"""
Tenant enforcement permission.

This is the real cross-tenant-access guard: since auth.User is a single
global table (usernames are unique platform-wide, not per-school), a
user's UserProfile.organization is what actually determines which
tenant's data they may touch. Fails CLOSED - if the request's tenant
couldn't be resolved at all, access is denied rather than silently
returning unscoped data.
"""
from rest_framework.permissions import BasePermission

from accounts.permissions import get_role, get_group_access_for, SUPER_ADMIN

from .features import organization_has_feature


class IsSameTenant(BasePermission):
    message = "This account does not have access to the requested organization's data."

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False

        organization = getattr(request, 'organization', None)
        if organization is None:
            return False

        # Platform super admins (managing many schools) may act inside any
        # school they select. get_role() also recognises a Django superuser who
        # has no UserProfile, which is exactly what `createsuperuser` makes.
        role = get_role(request.user)
        if role == SUPER_ADMIN:
            return True

        # A group_admin acting in a member school (validated by TenantMiddleware).
        access = get_group_access_for(request.user)
        if access is not None:
            return access.organization_id == organization.id

        profile = getattr(request.user, 'profile', None)
        if profile is None:
            return False
        return profile.organization_id == organization.id


class IsSuperAdmin(BasePermission):
    """Platform-owner only - managing Organizations/Schools/Subscriptions themselves."""
    message = "Only platform administrators can manage organizations."

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        return get_role(request.user) == SUPER_ADMIN


class HasFeature(BasePermission):
    """
    Gates an add-on module's API to organizations whose subscription plan
    includes it. The ViewSet declares which feature it needs via a
    `required_feature` class attribute (a key from tenants.features.FEATURE_KEYS):

        class VehicleViewSet(viewsets.ModelViewSet):
            required_feature = 'transport'
            permission_classes = [IsAuthenticated, HasFeature]

    super_admin bypasses this (platform staff need to see everything
    regardless of any one org's plan, same convention as IsSameTenant).

    Unlike IsSameTenant, this fails OPEN when the tenant can't be
    resolved at all (request.organization is None) - that's not this
    permission's security boundary to enforce (IsSameTenant already
    handles cross-tenant access denial). Blocking here is purely about
    "does this org's plan include this module", which only makes sense
    to check once we actually know the org.
    """
    message = "This school's plan does not include this module."

    def has_permission(self, request, view):
        feature_key = getattr(view, 'required_feature', None)
        if feature_key is None:
            # ViewSet forgot to declare one - fail closed rather than
            # silently allow, so a missing attribute is loud in testing.
            return False

        if not request.user or not request.user.is_authenticated:
            return False

        if get_role(request.user) == SUPER_ADMIN:
            return True

        organization = getattr(request, 'organization', None)
        if organization is None:
            return True

        return organization_has_feature(organization, feature_key)
