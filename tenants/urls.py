from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .audit_views import AuditLogViewSet
from .views_groups import SchoolGroupViewSet
from .views import (
    OrganizationViewSet,
    SchoolViewSet,
    SubscriptionPlanViewSet,
    MyOrganizationView,
    BrandingView,
    SignupView,
    DemoLoginView,
)

router = DefaultRouter()
router.register(r'organizations', OrganizationViewSet, basename='organization')
router.register(r'schools', SchoolViewSet, basename='school')
router.register(r'audit-log', AuditLogViewSet, basename='audit-log')
router.register(r'groups', SchoolGroupViewSet, basename='school-group')
router.register(r'plans', SubscriptionPlanViewSet, basename='subscription-plan')

urlpatterns = [
    path('branding/', BrandingView.as_view(), name='branding'),
    path('my-organization/', MyOrganizationView.as_view(), name='my-organization'),
    path('signup/', SignupView.as_view(), name='signup'),
    path('demo-login/', DemoLoginView.as_view(), name='demo-login'),
    path('', include('tenants.urls_assets')),
    path('', include(router.urls)),
]
