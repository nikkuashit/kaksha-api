"""
Notifications URL Configuration

API endpoints for notifications, preferences, templates, batches, FCM device management,
and WhatsApp Business API integration.
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    NotificationTemplateViewSet,
    NotificationPreferenceViewSet,
    NotificationViewSet,
    NotificationBatchViewSet,
    DeviceTokenViewSet,
    PushNotificationAdminViewSet,
    BusNotificationPreferenceViewSet,
)
from .whatsapp_views import (
    WhatsAppTemplateViewSet,
    WhatsAppMessageViewSet,
    WhatsAppSendViewSet,
    WhatsAppWebhookView,
)

router = DefaultRouter()
router.register(r'templates', NotificationTemplateViewSet, basename='notification-template')
router.register(r'preferences', NotificationPreferenceViewSet, basename='notification-preference')
router.register(r'notifications', NotificationViewSet, basename='notification')
router.register(r'batches', NotificationBatchViewSet, basename='notification-batch')
router.register(r'devices', DeviceTokenViewSet, basename='device-token')
router.register(r'push', PushNotificationAdminViewSet, basename='push-notification')
router.register(r'bus-preferences', BusNotificationPreferenceViewSet, basename='bus-notification-preference')

# WhatsApp endpoints (FR114-FR117)
router.register(r'whatsapp/templates', WhatsAppTemplateViewSet, basename='whatsapp-template')
router.register(r'whatsapp/messages', WhatsAppMessageViewSet, basename='whatsapp-message')
router.register(r'whatsapp/send', WhatsAppSendViewSet, basename='whatsapp-send')

urlpatterns = [
    # Notification Hub (must come before the router so 'hub/' is never read as a router prefix)
    path('hub/', include('notifications.hub.urls')),
    path('', include(router.urls)),
    # WhatsApp webhook (no auth required for webhook verification)
    path('whatsapp/webhook/', WhatsAppWebhookView.as_view(), name='whatsapp-webhook'),
]
