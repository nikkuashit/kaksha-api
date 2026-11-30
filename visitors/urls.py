"""
Visitor Management URLs
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    VisitorPurposeViewSet,
    VisitorViewSet,
    VisitorPassViewSet,
    VisitorFeedbackViewSet,
)

# Create router and register viewsets
router = DefaultRouter()
router.register(r'purposes', VisitorPurposeViewSet, basename='visitor-purpose')
router.register(r'visitors', VisitorViewSet, basename='visitor')
router.register(r'passes', VisitorPassViewSet, basename='visitor-pass')
router.register(r'feedback', VisitorFeedbackViewSet, basename='visitor-feedback')

urlpatterns = [
    path('', include(router.urls)),
]
