from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission

from . import twofactor
from .capabilities import can, platform_role


class IsPlatformStaff(BasePermission):
    """Any platform role (the owner or a team member). Does NOT need the 2FA step-up: it is what shows the person
    they must do it (/platform/me/, /platform/2fa/...)."""
    message = 'This area is for the Kaksha team.'

    def has_permission(self, request, view):
        return platform_role(request.user) is not None


def HasCapability(capability):
    """Permission class that needs one named capability, e.g. HasCapability('team.write')."""
    class _HasCapability(BasePermission):
        message = 'Your role does not allow this.'

        def has_permission(self, request, view):
            if not can(request.user, capability):
                return False
            if twofactor.required() and not twofactor.verified(request):
                raise PermissionDenied({'detail': 'Two-factor sign-in is needed first.', 'code': 'two_factor_required'})
            return True

    _HasCapability.__name__ = f'HasCapability_{capability.replace(".", "_")}'
    return _HasCapability
