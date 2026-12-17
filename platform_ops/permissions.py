from rest_framework.permissions import BasePermission

from .capabilities import can, platform_role


class IsPlatformStaff(BasePermission):
    """Any platform role (the owner or a team member)."""
    message = 'This area is for the Kaksha team.'

    def has_permission(self, request, view):
        return platform_role(request.user) is not None


def HasCapability(capability):
    """Permission class that needs one named capability, e.g. HasCapability('team.write')."""
    class _HasCapability(BasePermission):
        message = 'Your role does not allow this.'

        def has_permission(self, request, view):
            return can(request.user, capability)

    _HasCapability.__name__ = f'HasCapability_{capability.replace(".", "_")}'
    return _HasCapability
