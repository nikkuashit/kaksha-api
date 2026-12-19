"""
Tenant resolution middleware.

Resolves the current Organization for a request from (in priority order):
1. Subdomain of the request host (production pattern: <slug>.kaksha.curiositydesk.com,
   or an Organization's custom `domain`)
2. `X-Org-Slug` header (local dev / API clients without subdomain routing)
3. `settings.DEFAULT_DEV_ORG_SLUG`, but ONLY when DEBUG=True - a convenience
   fallback so existing local dev workflows (seed scripts, manual API
   testing) keep working without every request needing the header.

Attaches the resolved Organization (or None if unresolved) to
`request.organization`, and sets the same value in a context var for the
duration of the request so TenantScopedManager can filter querysets
without every ViewSet needing to read request.organization explicitly.
"""
from django.conf import settings
from django.http import JsonResponse

from accounts.authentication import get_jwt_user
from .context import (
    GroupAccess, reset_current_organization_id, reset_group_access, set_current_organization_id,
    set_group_access,
)
from .context import get_group_access as request_group_access
from .models import Organization

# Hosts that never carry a tenant subdomain (bare domain, localhost, IPs)
_NON_TENANT_HOST_PREFIXES = ('localhost', '127.0.0.1', 'testserver')

_SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS')

# Public / pre-login endpoints that never run the membership check, even if
# the client happens to send a (possibly stale) bearer token.
_PUBLIC_PATHS = (
    '/auth/login/',
    '/auth/logout/',
    '/auth/token/refresh/',
    '/health/',
    '/tenants/branding/',
    '/tenants/signup/',
    '/tenants/demo-login/',
)

# What a user who still has to change their password may call.
_PASSWORD_CHANGE_ALLOWED_PATHS = _PUBLIC_PATHS + (
    '/auth/user/',
    '/accounts/users/change-password/',
    '/accounts/users/me/',
)


# What company-console staff (sales, accounts, support: people with no school) may call. Nothing else.
_PLATFORM_ALLOWED_PREFIXES = (
    '/platform/', '/auth/', '/accounts/users/me/', '/accounts/users/change-password/', '/health/',
)

# Group-level (not school-scoped) paths: a group_admin's X-Org-Slug is ignored there.
_GROUP_LEVEL_PREFIXES = ('/groups/', '/auth/', '/tenants/groups/')

# A read-only group viewer may still change their own password / sign out.
_VIEWER_WRITE_EXEMPT = _PUBLIC_PATHS + (
    '/accounts/users/change-password/',
    '/auth/password/change/',
)

# Clinical / pastoral apps a group viewer must never reach (medical records, behaviour log
# with private notes and counsellor entries).
_VIEWER_BLOCKED_PREFIXES = ('/health/', '/conduct/')


def _forbidden(detail, code):
    return JsonResponse({'detail': detail, 'code': code}, status=403)


def _resolve_slug_from_host(host: str):
    """
    Tenant slug from the Host header.

    - `<slug>.<TENANT_BASE_DOMAIN>` -> slug (unless reserved, e.g. `api`)
    - the bare base domain, localhost, IPs -> None
    - any other host -> slug of the Organization whose `domain` matches
      (custom domains), else None
    """
    host = host.split(':')[0].lower().rstrip('.')
    if not host or any(host == p or host.startswith(p + '.') for p in _NON_TENANT_HOST_PREFIXES):
        return None

    base = getattr(settings, 'TENANT_BASE_DOMAIN', '').lower()
    if base and (host == base or host.endswith('.' + base)):
        prefix = host[: -len(base)].rstrip('.')
        if not prefix:
            return None
        slug = prefix.split('.')[-1]
        if slug in getattr(settings, 'RESERVED_SUBDOMAINS', ()):
            return None
        return slug

    org = Organization.objects.filter(domain__iexact=host, is_active=True).only('slug').first()
    return org.slug if org else None


class TenantMiddleware:
    """
    Resolves the school, then (defence in depth for every app) checks that a
    logged-in non-super_admin actually belongs to it:

    - JWT user's school differs from the resolved one -> 403
    - no school resolved from host/header -> the user's OWN school is used
      (mobile clients send no header)
    - non-super_admin without a school (or in a deactivated one) -> 403
    - super_admin is never restricted
    - requests without a valid JWT are left alone (login, signup, branding,
      webhooks, public verify, expired tokens -> DRF answers 401)
    - a user whose profile has must_change_password set can only reach the
      login/logout/refresh/user/change-password endpoints (403 with
      code=password_change_required)

    This does not filter rows; each app still scopes its own querysets.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        # Import the URLconf NOW, while no school is set. Django imports it
        # lazily on the first request, and a view class with a class-level
        # `queryset = ScopedModel.objects.all()` would otherwise bake that
        # first request's school filter into the queryset for every later
        # request (cross-school data, or empty lists).
        from django.urls import get_resolver
        get_resolver().url_patterns

    @staticmethod
    def _platform_member(user):
        if getattr(user, 'profile', None) is not None:       # a school user is never platform staff
            return None
        from platform_ops.capabilities import get_member
        return get_member(user)

    @staticmethod
    def _lookin_session(request, user, member, organization, path):
        """The open look-in of this person in the school the request names, or None. A request to /platform/ or
        /auth/ is never a look-in request, and two-factor (when required) and the first password change come first."""
        if organization is None or path.startswith(('/platform/', '/auth/')) or member.must_change_password:
            return None
        from platform_ops import lookin, twofactor
        session = lookin.active_session(user, organization)
        if session is None:
            return None
        if twofactor.required() and not twofactor.verified_token(user, request.META.get(twofactor.HEADER, '')):
            return None
        return session

    @staticmethod
    def _platform_gate(path, member):
        if not path.startswith(_PLATFORM_ALLOWED_PREFIXES):
            return _forbidden('This account is for the company console only.', 'platform_staff_only')
        if (member.must_change_password and path != '/platform/me/' and not path.startswith('/auth/')
                and path not in _PASSWORD_CHANGE_ALLOWED_PATHS):
            return _forbidden('You must change your password before using the app.', 'password_change_required')
        return None

    def __call__(self, request):
        # Use the raw Host header rather than request.get_host() - the
        # latter validates against ALLOWED_HOSTS and raises DisallowedHost,
        # which isn't this middleware's job to enforce (that happens
        # downstream); we just need the raw string for slug-parsing.
        host = request.META.get('HTTP_HOST', '')
        slug = _resolve_slug_from_host(host)

        if not slug:
            slug = request.headers.get('X-Org-Slug')

        organization = None
        if slug:
            organization = Organization.objects.filter(slug=slug.lower(), is_active=True).first()

        path = request.path
        user = None
        if request.META.get('HTTP_AUTHORIZATION') and path not in _PUBLIC_PATHS:
            user = get_jwt_user(request)

        group_token = None
        if user is not None:
            from accounts.permissions import get_raw_role, GROUP_ADMIN, SUPER_ADMIN
            raw_role = get_raw_role(user)
            if raw_role == GROUP_ADMIN:
                organization, access, error = self._resolve_group_admin(request, user, slug, organization)
                if error is not None:
                    return error
                if access is not None:
                    group_token = set_group_access(access)
            elif raw_role != SUPER_ADMIN and self._platform_member(user) is not None:
                # Company-console staff belong to no school: they get the /platform/ area and their own account
                # pages, and every school endpoint stays closed to them (the role checks return nothing for them).
                # The ONE exception is an open look-in (platform_ops.lookin): read-only, for that school only.
                member = self._platform_member(user)
                session = self._lookin_session(request, user, member, organization, path)
                if session is not None:
                    request._lookin = session
                    group_token = set_group_access(GroupAccess(
                        user_id=user.pk, organization_id=organization.id, group_id=None, role='viewer'))
                else:
                    blocked = self._platform_gate(path, member)
                    if blocked is not None:
                        return blocked
                    organization = None
            elif raw_role != SUPER_ADMIN:
                profile = getattr(user, 'profile', None)
                own_org = getattr(profile, 'organization', None) if profile else None
                if own_org is None or not own_org.is_active:
                    return _forbidden(
                        'This account is not attached to an active school.', 'no_organization'
                    )
                if organization is None and slug:
                    # A school was asked for explicitly but does not exist: say so instead of
                    # silently serving the user's own school. (super_admin is exempt: no school
                    # context is a valid platform-level state for them.)
                    return JsonResponse(
                        {'detail': f'Unknown school "{slug[:60]}".', 'code': 'unknown_organization'}, status=404)
                if organization is None:
                    organization = own_org
                elif organization.id != own_org.id:
                    return _forbidden(
                        "This account does not have access to the requested school.",
                        'organization_mismatch',
                    )
            elif organization is None and not slug and settings.DEBUG:
                slug = getattr(settings, 'DEFAULT_DEV_ORG_SLUG', None)
                if slug:
                    organization = Organization.objects.filter(slug=slug, is_active=True).first()

            if path.startswith('/groups/'):
                organization = None  # group endpoints are never school-scoped, whatever the header says

            profile = getattr(user, 'profile', None)
            if (
                profile is not None
                and profile.must_change_password
                and path not in _PASSWORD_CHANGE_ALLOWED_PATHS
            ):
                return _forbidden(
                    'You must change your password before using the app.',
                    'password_change_required',
                )
            if group_token is not None:
                blocked = self._viewer_block(request, path)
                if blocked is not None:
                    reset_group_access(group_token)
                    return blocked
        elif organization is None and not slug and settings.DEBUG:
            slug = getattr(settings, 'DEFAULT_DEV_ORG_SLUG', None)
            if slug:
                organization = Organization.objects.filter(slug=slug, is_active=True).first()

        request.organization = organization
        token = set_current_organization_id(organization.id if organization else None)
        try:
            response = self.get_response(request)
        finally:
            reset_current_organization_id(token)
            if group_token is not None:
                try:
                    reset_group_access(group_token)
                except ValueError:  # already reset on the early-return path
                    pass
        return response

    @staticmethod
    def _resolve_group_admin(request, user, slug, organization):
        """-> (organization, GroupAccess|None, error_response|None) for a group_admin.

        Never falls back to another school: no slug means no school (school-scoped
        endpoints then answer 403), and a slug outside the user's active groups is 403.
        """
        from .models import GroupMembership
        path = request.path
        if path.startswith(_GROUP_LEVEL_PREFIXES) or not slug:
            return None, None, None
        if organization is None:
            return None, None, JsonResponse(
                {'detail': f'Unknown school "{slug[:60]}".', 'code': 'unknown_organization'}, status=404)
        membership = None
        if organization.group_id:
            membership = (GroupMembership.objects
                          .filter(user=user, group_id=organization.group_id, is_active=True,
                                  group__is_active=True).first())
        if membership is None:
            return None, None, _forbidden(
                "This account does not have access to the requested school.", 'organization_mismatch')
        return organization, GroupAccess(
            user_id=user.pk, organization_id=organization.id, group_id=membership.group_id,
            role=membership.role), None

    @staticmethod
    def _viewer_block(request, path):
        """403 for a group viewer's writes and for clinical/pastoral apps; None otherwise."""
        access = request_group_access()
        if access is None or access.role != 'viewer':
            return None
        if request.method not in _SAFE_METHODS and path not in _VIEWER_WRITE_EXEMPT:
            return _forbidden('Group viewers have read-only access.', 'group_viewer_read_only')
        if path.startswith(_VIEWER_BLOCKED_PREFIXES):
            return _forbidden(
                'Medical and counselling records are not available to group viewers.', 'group_viewer_restricted')
        return None


class BlockDemoWritesMiddleware:
    """
    Blocks unsafe HTTP methods (POST/PUT/PATCH/DELETE) for any user whose
    UserProfile has is_demo=True, platform-wide, regardless of which
    ViewSet handles the request.

    This is deliberately a middleware, not a DRF permission class: nearly
    every ViewSet sets its own explicit `permission_classes`, which
    replaces DRF's defaults - a permission added only to the defaults would
    silently never run for those views. A middleware runs unconditionally.

    Reuses the JWT user authenticated once per request (get_jwt_user).
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (request.method not in _SAFE_METHODS and request.META.get('HTTP_AUTHORIZATION')
                and not request.path.rstrip('/').endswith(('/tenants/demo-login', '/tenants/signup'))):
            # (demo-login/signup are exempt: they only SWITCH which account you use, and a
            # visitor may still hold a demo token when they ask for another role or sign up.)
            user = get_jwt_user(request)
            if user is not None:
                profile = getattr(user, 'profile', None)
                if profile and profile.is_demo:
                    return JsonResponse(
                        {'detail': "This is a read-only demo account - changes aren't saved."},
                        status=403,
                    )
        return self.get_response(request)
