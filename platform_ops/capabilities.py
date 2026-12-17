"""
Who may do what in the company console. Roles are bundles of named capabilities; every platform endpoint and screen
checks a capability, never a role name, so a role can be adjusted here without touching the views.

The OWNER (the Django super admin) has every capability. Platform staff never see school data: sales and accounts get
school-level BUSINESS facts only (name, plan, student count, usage); support gets more, only through audited tools.
"""
from accounts.permissions import SUPER_ADMIN, get_raw_role

OWNER = 'owner'
ASSIGNABLE_ROLES = ('sales', 'accounts', 'support', 'analyst')     # what the owner may give to a team member
ROLE_LABELS = {
    'owner': 'Owner', 'sales': 'Sales and marketing', 'accounts': 'Accounts', 'support': 'Support',
    'analyst': 'Analyst (read-only)',
}
EVERYTHING = '*'

ROLE_CAPABILITIES = {
    OWNER: (EVERYTHING,),
    'sales': (
        'schools.read_basic', 'leads.read', 'leads.write', 'demos.read', 'demos.write', 'funnel.read',
        'campaigns.read', 'campaigns.write', 'content.write',
    ),
    'accounts': (
        'schools.read_basic', 'subscriptions.read', 'subscriptions.write', 'invoices.read', 'invoices.write',
        'payments.read', 'usage.read', 'reports.finance',
    ),
    'support': (
        'schools.read_basic', 'schools.health', 'tickets.read', 'tickets.write', 'kb.write', 'users.reset_password',
        'features.write', 'lookin.request',
    ),
    'analyst': ('schools.read_basic', 'dashboards.read', 'funnel.read', 'usage.read', 'reports.finance'),
}
# Every platform member may do these.
COMMON = ('me.read', 'search.read')


def get_member(user):
    """The active PlatformMember of a user, or None."""
    if user is None or not getattr(user, 'is_authenticated', False) or not user.is_active:
        return None
    member = getattr(user, 'platform_member', None)       # RelatedObjectDoesNotExist is an AttributeError
    return member if member is not None and member.is_active else None


def platform_role(user):
    """'owner' for the super admin, the member's role for platform staff, else None (a school user)."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return None
    if get_raw_role(user) == SUPER_ADMIN:
        return OWNER
    member = get_member(user)
    return member.role if member else None


def capabilities_for(role):
    if role not in ROLE_CAPABILITIES:
        return ()                       # not a platform role: nothing, not even the common ones
    return tuple(ROLE_CAPABILITIES[role]) + COMMON


def can(user, capability):
    role = platform_role(user)
    if role is None:
        return False
    caps = capabilities_for(role)
    return EVERYTHING in caps or capability in caps
