from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .audit_views import AuditLogViewSet
from .views_groups import SchoolGroupViewSet
from .views_pricing import (
    ModulePriceViewSet, MyQuoteView, NotificationTierViewSet, PreviewView, PricingConfigView,
    PublicPricingView,
)
from .views import (
    OrganizationViewSet,
    SchoolViewSet,
    SubscriptionPlanViewSet,
    MyOrganizationView,
    BrandingView,
    SignupView,
    SignupConfigView,
    SignupCodeRequestView,
    SignupCodeConfirmView,
    DemoLoginView,
)

router = DefaultRouter()
router.register(r'organizations', OrganizationViewSet, basename='organization')
router.register(r'schools', SchoolViewSet, basename='school')
router.register(r'audit-log', AuditLogViewSet, basename='audit-log')
router.register(r'groups', SchoolGroupViewSet, basename='school-group')
router.register(r'pricing/modules', ModulePriceViewSet, basename='pricing-module')
router.register(r'pricing/notification-tiers', NotificationTierViewSet, basename='pricing-tier')
router.register(r'plans', SubscriptionPlanViewSet, basename='subscription-plan')

urlpatterns = [
    path('branding/', BrandingView.as_view(), name='branding'),
    path('my-organization/', MyOrganizationView.as_view(), name='my-organization'),
    path('my-organization/quote/', MyQuoteView.as_view(), name='my-organization-quote'),
    path('pricing/config/', PricingConfigView.as_view(), name='pricing-config'),
    path('pricing/preview/', PreviewView.as_view(), name='pricing-preview'),
    path('pricing/public/', PublicPricingView.as_view(), name='pricing-public'),
    path('signup/', SignupView.as_view(), name='signup'),
    path('signup/config/', SignupConfigView.as_view(), name='signup-config'),
    path('signup/code/', SignupCodeRequestView.as_view(), name='signup-code'),
    path('signup/code/confirm/', SignupCodeConfirmView.as_view(), name='signup-code-confirm'),
    path('demo-login/', DemoLoginView.as_view(), name='demo-login'),
    path('', include('tenants.urls_assets')),
    path('', include(router.urls)),
]
