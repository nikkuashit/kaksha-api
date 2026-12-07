from datetime import datetime, timezone as dt_timezone

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework_simplejwt.tokens import RefreshToken
from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit

from academics.models import Student
from accounts.serializers import JWTUserDetailsSerializer
from .models import Organization, School, Subscription, SubscriptionPlan
from accounts.permissions import is_super_admin, IsSuperAdmin
from .features import FEATURE_KEYS, organization_has_feature
from .pricing import calculate_pricing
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
    student_count = Student.all_objects.filter(
        organization=organization, status='active'
    ).count()
    return calculate_pricing(student_count)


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
        organization = getattr(request, 'organization', None)
        # A school user always gets their OWN school, never another one
        # named by a header/subdomain; only super_admin may pick.
        if not is_super_admin(request.user):
            profile = getattr(request.user, 'profile', None)
            own = getattr(profile, 'organization', None)
            if own is None:
                return Response({'detail': 'This account is not attached to a school.'}, status=403)
            if organization is not None and organization.id != own.id:
                return Response({'detail': 'Not allowed to view another school.'}, status=403)
            organization = own
        if organization is None:
            return Response({'detail': 'No organization resolved for this request.'}, status=404)

        return Response({
            'organization': OrganizationSerializer(organization).data,
            'features': {key: organization_has_feature(organization, key) for key in FEATURE_KEYS},
            'pricing': _pricing_response_for(organization),
        })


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

        organization = getattr(request, 'organization', None)
        return Response({
            'product_name': PRODUCT_NAME,
            'organization': None if organization is None else {
                'slug': organization.slug,
                'name': get_school_name(organization),
                'location': get_school_location(organization),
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
            },
            status=status.HTTP_201_CREATED,
        )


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
