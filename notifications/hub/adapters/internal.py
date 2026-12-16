"""In-app and push adapters: wrap the existing Notification model and push pipeline."""
from django.utils import timezone

from .base import ChannelAdapter, SendResult

PRIORITY = {1: 'low', 2: 'normal', 3: 'high', 4: 'high', 5: 'urgent'}


class InAppAdapter(ChannelAdapter):
    name = 'internal'
    channel = 'in_app'

    def send(self, delivery, rendered, contact=''):
        from ...models import Notification
        user = delivery.recipient
        if user is None:
            return SendResult(False, error_code='no_user')
        prefs = getattr(user, 'notification_preferences', None)
        event = delivery.event
        legacy = (event.payload or {}).get('inapp') or {}
        kind = legacy.get('event_type') or event.event_type
        if prefs is not None and not prefs.is_channel_enabled('in_app', kind):
            return SendResult(False, error_code='user_pref_off', skipped=True)
        meta = {'event_id': str(event.id), 'delivery_id': str(delivery.id)}
        if event.student_id:
            meta['student_id'] = str(event.student_id)
        meta.update(legacy.get('metadata') or {})
        n = Notification.objects.create(
            user=user, title=(legacy.get('title') or rendered.title)[:255], body=legacy.get('body') or rendered.body,
            channel='in_app', event_type=kind,
            related_model=legacy.get('related_model') or 'notifications.NotificationEvent',
            related_object_id=legacy.get('related_object_id') or event.id,
            status='sent', sent_at=timezone.now(), priority=legacy.get('priority') or PRIORITY.get(event.severity, 'normal'),
            metadata=meta)
        return SendResult(True, provider_id=str(n.id), delivered=True)


class PushAdapter(ChannelAdapter):
    name = 'fcm'
    channel = 'push'

    def send(self, delivery, rendered, contact=''):
        from ...push import send_push
        user = delivery.recipient
        if user is None:
            return SendResult(False, error_code='no_user', skipped=True)
        event = delivery.event
        legacy = (event.payload or {}).get('inapp') or {}
        data = {'event_type': event.event_type, 'event_id': str(event.id), 'severity': event.severity}
        data.update(legacy.get('data') or {})
        sent = send_push([user], legacy.get('title') or rendered.title, legacy.get('body') or rendered.body,
                         data, organization=event.organization)
        if sent > 0:
            return SendResult(True, delivered=True)
        return SendResult(False, error_code='no_device', skipped=True)
