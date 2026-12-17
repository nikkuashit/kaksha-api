from datetime import datetime, timezone as dt_timezone

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework_simplejwt.tokens import RefreshToken
from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit

from accounts.serializers import JWTUserDetailsSerializer
from .models import Organization, School, Subscription, SubscriptionPlan
from accounts.permissions import get_group_access_for, get_raw_role, is_super_admin, IsSuperAdmin
from .features import FEATURE_KEYS, organization_has_feature
from . import pricing_engine
from .demo import get_or_create_demo_environment, DEMO_ROLES, DEFAULT_ROLE
from .serializers import (
    OrganizationSerializer,
    OrganizationCreateSerializer,
    SchoolSerializer,
    SubscriptionSerializer,
    SubscriptionPlanSerializer,
    SignupSerializer,
)


def _pricing_response_for(organization):
    """Legacy flat pricing shape (student_count, subtotal, gst_amount, ...) + `breakdown`."""
    return pricing_engine.calculate_pricing_from_quote(pricing_engine.quote(organization))


def _token_response_for(user):
    """Same {access, refresh, user} shape as dj-rest-auth's JWT login
    response, so the frontend's existing authService storage logic works
    unchanged for signup/demo-login too."""
    refresh = RefreshToken.for_user(user)
    return {
        'access': str(refresh.access_token),
        'refresh': str(refresh),
        'user': JWTUserDetailsSerializer(user).data,
    }


def resolve_own_organization(request):
    """(organization, None) for the school this request may see as "its own", else
    (None, error Response). A school user always gets their OWN school, never another one named
    by a header/subdomain; only super_admin may pick."""
    organization = getattr(request, 'organization', None)
    acting = get_group_access_for(request.user)
    if acting is not None and organization is not None and organization.id == acting.organization_id:
        pass  # group_admin acting in a member school (middleware validated the membership)
    elif get_raw_role(request.user) == 'group_admin':
        return None, Response({'detail': 'Send X-Org-Slug of a school in your group.'}, status=403)
    elif not is_super_admin(request.user):
        profile = getattr(request.user, 'profile', None)
        own = getattr(profile, 'organization', None)
        if own is None:
            return None, Response({'detail': 'This account is not attached to a school.'}, status=403)
        if organization is not None and organization.id != own.id:
            return None, Response({'detail': 'Not allowed to view another school.'}, status=403)
        organization = own
    if organization is None:
        return None, Response({'detail': 'No organization resolved for this request.'}, status=404)
    return organization, None


class OrganizationViewSet(viewsets.ModelViewSet):
    """
    Platform-level Organization management - super_admin only. This is the
    tenant onboarding surface: create an Organization+School, list
    existing tenants, deactivate one.
    """
    queryset = Organization.objects.all().select_related('school', 'subscription__plan')
    serializer_class = OrganizationSerializer
    permission_classes = [IsSuperAdmin]

    def create(self, request, *args, **kwargs):
        serializer = OrganizationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = serializer.save()
        return Response(
            OrganizationSerializer(organization).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=['get'])
    def subscription(self, request, pk=None):
        organization = self.get_object()
        sub = Subscription.objects.filter(organization=organization).first()
        if not sub:
            return Response({'detail': 'No subscription found for this organization.'}, status=404)
        return Response(SubscriptionSerializer(sub).data)

    @action(detail=True, methods=['get'])
    def pricing(self, request, pk=None):
        """
        Pricing breakdown for this organization based on its current
        active-student count: ₹10/student + 18% GST capped at ₹50.
        `amount_payable` is always 0 - no payment gateway is integrated
        yet, this is for planning/display only.
        """
        organization = self.get_object()
        return Response(_pricing_response_for(organization))

    @action(detail=True, methods=['get'], url_path='quote')
    def quote(self, request, pk=None):
        """Itemised quote for `?period=YYYY-MM` (default this month): base, modules, notification
        tier, usage overage, discount, GST. `amount_payable` is 0 until billing is enforced."""
        from .views_pricing import parse_period, quote_payload
        organization = self.get_object()
        period, err = parse_period(request)
        if err:
            return err
        return Response(quote_payload(organization, period, request.query_params.get('cycle') == 'annual'))

    @action(detail=True, methods=['get', 'patch'], url_path='subscription-pricing')
    def subscription_pricing(self, request, pk=None):
        """GET/PATCH this school's notification tier and custom per-student price.
        PATCH {notification_tier: key|null, custom_price_per_student: number|null}."""
        from rest_framework import serializers as drf_serializers
        from .models import NotificationTier
        from .views_pricing import _decimal_or_none, parse_period, quote_payload
        organization = self.get_object()
        sub = Subscription.objects.filter(organization=organization).select_related(
            'plan', 'notification_tier').first()
        if sub is None:
            return Response({'detail': 'No subscription found for this organization.'}, status=404)
        if request.method == 'PATCH':
            data = request.data
            if not any(k in data for k in ('notification_tier', 'custom_price_per_student')):
                return Response({'detail': 'Send notification_tier and/or custom_price_per_student.'}, status=400)
            before = {'notification_tier': sub.notification_tier.key if sub.notification_tier else None,
                      'custom_price_per_student': (str(sub.custom_price_per_student)
                                                   if sub.custom_price_per_student is not None else None)}
            fields = ['updated_at']
            if 'notification_tier' in data:
                key = data.get('notification_tier')
                if key in (None, '', 'none'):
                    sub.notification_tier = None
                else:
                    tier = NotificationTier.objects.filter(key=key, active=True).first()
                    if tier is None:
                        return Response({'notification_tier': ['Unknown or inactive tier.']}, status=400)
                    sub.notification_tier = tier
                fields.append('notification_tier')
            if 'custom_price_per_student' in data:
                try:
                    sub.custom_price_per_student = _decimal_or_none(
                        data.get('custom_price_per_student'), 'custom_price_per_student')
                except drf_serializers.ValidationError as exc:
                    return Response(exc.detail, status=400)
                fields.append('custom_price_per_student')
            sub.save(update_fields=fields)
            after = {'notification_tier': sub.notification_tier.key if sub.notification_tier else None,
                     'custom_price_per_student': (str(sub.custom_price_per_student)
                                                  if sub.custom_price_per_student is not None else None)}
            from .audit import record_audit
            record_audit(request, organization, 'update', sub, before=before, after=after,
                         extra={'pricing': True})
        period, err = parse_period(request)
        if err:
            return err
        return Response(quote_payload(organization, period))

    @action(detail=True, methods=['get', 'patch'], url_path='features')
    def features(self, request, pk=None):
        """
        This school's add-on switches. GET returns the effective flags, the plan's
        flags and the school's own overrides. PATCH {features: {key: true|false|null}}
        sets or (null) clears a per-school override; the shared plan is never touched.
        """
        organization = self.get_object()
        sub = Subscription.objects.filter(organization=organization).select_related('plan').first()
        if sub is None:
            return Response({'detail': 'No subscription found for this organization.'}, status=404)
        if request.method == 'PATCH':
            incoming = request.data.get('features')
            if not isinstance(incoming, dict) or not incoming:
                return Response({'features': ['Send an object of feature flags.']}, status=400)
            unknown = [k for k in incoming if k not in FEATURE_KEYS]
            if unknown:
                return Response({'features': [f'Unknown feature(s): {", ".join(sorted(map(str, unknown)))}']}, status=400)
            bad = [k for k, v in incoming.items() if v is not None and not isinstance(v, bool)]
            if bad:
                return Response({'features': [f'Use true, false or null for: {", ".join(sorted(bad))}']}, status=400)
            overrides = dict(sub.feature_overrides or {})
            for key, value in incoming.items():
                if value is None:
                    overrides.pop(key, None)
                else:
                    overrides[key] = value
            sub.feature_overrides = overrides
            sub.save(update_fields=['feature_overrides', 'updated_at'])
            from .audit import record_audit
            record_audit(request, organization, 'update', sub,
                         extra={'changed_features': sorted(incoming)})
        plan_features = sub.plan.features or {}
        return Response({
            'features': {key: organization_has_feature(organization, key) for key in FEATURE_KEYS},
            'plan_features': {key: bool(plan_features.get(key, False)) for key in FEATURE_KEYS},
            'overrides': sub.feature_overrides or {},
            'subscription_status': sub.status,
        })


class SchoolViewSet(viewsets.ModelViewSet):
    """Platform-level School profile management - super_admin only."""
    queryset = School.objects.all().select_related('organization')
    serializer_class = SchoolSerializer
    permission_classes = [IsSuperAdmin]


class SubscriptionPlanViewSet(viewsets.ModelViewSet):
    """
    Manage subscription plans, including which add-on modules (`features`)
    each plan includes. Read is public (the signup wizard's plan-selection
    step needs this before the visitor has an account); writes are
    super_admin only.
    """
    queryset = SubscriptionPlan.objects.filter(is_active=True)
    serializer_class = SubscriptionPlanSerializer

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            return [AllowAny()]
        return [IsSuperAdmin()]


class MyOrganizationView(APIView):
    """
    GET /tenants/my-organization/ - the current request's resolved
    organization (via subdomain/X-Org-Slug), its enabled feature flags,
    and its pricing breakdown. Used by the frontend to decide which
    add-on module nav items to show, without needing super_admin access.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        organization, error = resolve_own_organization(request)
        if error is not None:
            return error
        acting = get_group_access_for(request.user)

        from .views_assets import public_identity

        group = organization.group
        identity = public_identity(request, organization)
        org_data = OrganizationSerializer(organization).data
        org_data['logo_url'] = identity['logo_url']
        org_data['cover_url'] = identity['cover_url']
        org_data['theme_color'] = identity['theme_color']
        org_data['theme_foreground'] = identity['theme_foreground']
        data = {
            'organization': org_data,
            'features': {key: organization_has_feature(organization, key) for key in FEATURE_KEYS},
            'pricing': _pricing_response_for(organization),
            'group': {'id': str(group.id), 'name': group.name, 'slug': group.slug} if group else None,
        }
        if acting is not None:
            data['acting_as_group_admin'] = True
            data['group_role'] = acting.role
        return Response(data)


class BrandingView(APIView):
    """
    GET /tenants/branding/ - public, pre-login branding for the tenant
    resolved from the request (subdomain / X-Org-Slug). Deliberately
    exposes only display fields so login pages can show the school's name.
    Returns the product name with `organization: null` when no tenant
    is resolved (e.g. the bare kaksha.curiositydesk.com landing domain).
    """
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = []  # fetched on every page load, often from one school NAT

    def get(self, request):
        from .branding import PRODUCT_NAME, get_school_name, get_school_location

        from .views_assets import public_identity

        organization = getattr(request, 'organization', None)
        identity = public_identity(request, organization) if organization is not None else None
        return Response({
            'product_name': PRODUCT_NAME,
            'organization': None if organization is None else {
                'slug': organization.slug,
                'name': get_school_name(organization),
                'location': get_school_location(organization),
                # Logo and cover are intentionally public (login page). Never signatures.
                'logo_url': identity['logo_url'],
                'cover_url': identity['cover_url'],
                # Brand colour so the login page can be themed before sign-in (null = default).
                'theme_color': identity['theme_color'],
                'theme_foreground': identity['theme_foreground'],
            },
        })


class SignupView(APIView):
    """
    POST /tenants/signup/ - public self-serve onboarding. Creates the
    Organization + School + trial Subscription + the school's first admin
    account in one call, and returns JWT tokens so the new admin is
    immediately logged in ("ready to go" = actually logged into /admin,
    not "check your email").
    """
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = 'signup'

    def post(self, request):
        serializer = SignupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = serializer.save()

        return Response(
            {
                **_token_response_for(result['user']),
                'organization': OrganizationSerializer(result['organization']).data,
                'pricing': _pricing_response_for(result['organization']),
            },
            status=status.HTTP_201_CREATED,
        )


def _code_error_response(err):
    response = Response({'detail': err.message}, status=err.status)
    if err.retry_after:
        response['Retry-After'] = str(err.retry_after)
    return response


class SignupConfigView(APIView):
    """GET /tenants/signup/config/ - public. Lets the sign-up form know whether it must ask for verification codes."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        from django.conf import settings as dj_settings
        from .signup_verification import verification_required
        return Response({'verification_required': verification_required(),
                         'code_length': 6,
                         'code_expires_in': getattr(dj_settings, 'SIGNUP_CODE_TTL_SECONDS', 600),
                         'resend_after': getattr(dj_settings, 'SIGNUP_CODE_RESEND_SECONDS', 60)})


class SignupCodeRequestView(APIView):
    """POST /tenants/signup/code/ {channel: 'email'|'phone', target} - sends a one-time code. Public, so it is
    limited hard (see tenants/signup_verification.py): per address, per caller, and for the whole platform."""
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = 'signup_code'

    def post(self, request):
        from . import signup_verification as sv
        from .audit import get_client_ip
        data = request.data if hasattr(request.data, 'get') else {}
        channel = str(data.get('channel') or '')
        try:
            if channel not in sv.CHANNELS:
                raise sv.CodeError('Choose email or phone.')
            return Response(sv.request_code(channel, data.get('target'), get_client_ip(request)))
        except sv.CodeError as err:
            return _code_error_response(err)


class SignupCodeConfirmView(APIView):
    """POST /tenants/signup/code/confirm/ {channel, target, code} -> {token}. The token is what sign-up needs."""
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = 'signup_code_confirm'

    def post(self, request):
        from . import signup_verification as sv
        data = request.data if hasattr(request.data, 'get') else {}
        channel = str(data.get('channel') or '')
        try:
            if channel not in sv.CHANNELS:
                raise sv.CodeError('Choose email or phone.')
            return Response({'token': sv.confirm_code(channel, data.get('target'), data.get('code'))})
        except sv.CodeError as err:
            return _code_error_response(err)


@method_decorator(ratelimit(key='ip', rate='30/m', block=True), name='dispatch')
@method_decorator(ratelimit(key='ip', rate='300/h', block=True), name='dispatch')
class DemoLoginView(APIView):
    """
    POST /tenants/demo-login/ - public. Optional JSON body {"role":
    "principal"|"teacher"|"parent"|"student"} (default principal) signs the
    visitor into the shared, self-provisioning "Demo Academy" sandbox (never
    real school data) as that role's dedicated demo user. Every demo account is
    read-only - BlockDemoWrites denies any POST/PUT/PATCH/DELETE for it
    platform-wide, so visitors can click around safely. Rate limited per IP.
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        data = request.data if hasattr(request.data, 'get') else {}
        role = data.get('role') or DEFAULT_ROLE
        if role not in DEMO_ROLES:
            return Response(
                {'detail': f"Unknown demo role. Choose one of: {', '.join(DEMO_ROLES)}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        organization, demo_user = get_or_create_demo_environment(role)
        payload = _token_response_for(demo_user)
        refresh_exp = RefreshToken(payload['refresh']).get('exp')
        return Response({
            **payload,
            'organization': OrganizationSerializer(organization).data,
            'role': role,
            'is_demo': True,
            'demo_expires': datetime.fromtimestamp(refresh_exp, tz=dt_timezone.utc).isoformat() if refresh_exp else None,
        })
