"""
URL Configuration for Communications App

Registers all communication-related viewsets including PTM system.
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    AnnouncementViewSet,
    CircularViewSet,
    MessageViewSet,
    SMSLogViewSet,
    EmailLogViewSet,
    PTMEventViewSet,
    PTMSlotViewSet,
    PTMBookingViewSet,
    CommunicationsStatsView,
)

# Create router and register viewsets
router = DefaultRouter()
router.register(r'announcements', AnnouncementViewSet, basename='announcement')
router.register(r'circulars', CircularViewSet, basename='circular')
router.register(r'messages', MessageViewSet, basename='message')
router.register(r'sms-logs', SMSLogViewSet, basename='smslog')
router.register(r'email-logs', EmailLogViewSet, basename='emaillog')

# PTM (Parent-Teacher Meeting) system
router.register(r'ptm-events', PTMEventViewSet, basename='ptmevent')
router.register(r'ptm-slots', PTMSlotViewSet, basename='ptmslot')
router.register(r'ptm-bookings', PTMBookingViewSet, basename='ptmbooking')

urlpatterns = [
    path('stats/', CommunicationsStatsView.as_view(), name='communications-stats'),
    path('', include(router.urls)),
]
