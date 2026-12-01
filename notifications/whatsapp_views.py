"""
WhatsApp Views (FR114-FR117)

API endpoints for WhatsApp Business API integration.
"""

import hashlib
import hmac
import json
import logging

from django.conf import settings
from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from django.http import HttpResponse

from .models import WhatsAppTemplate, WhatsAppMessage
from .whatsapp_serializers import (
    WhatsAppTemplateSerializer,
    WhatsAppMessageListSerializer,
    WhatsAppMessageDetailSerializer,
    SendWhatsAppTemplateSerializer,
    SendWhatsAppMediaSerializer,
    SendBulkWhatsAppSerializer,
    WhatsAppWebhookSerializer,
)
from .whatsapp import whatsapp_service
from accounts.permissions import IsSchoolAdmin
from tenants.mixins import TenantScopedViewSetMixin, require_organization, scope_by_organization

logger = logging.getLogger(__name__)


# ==============================================================================
# WHATSAPP TEMPLATE VIEWSET
# ==============================================================================

class WhatsAppTemplateViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing WhatsApp message templates.
    Admin only.

    FR115: Template message support for standard notifications
    """
    queryset = WhatsAppTemplate.objects.all()
    serializer_class = WhatsAppTemplateSerializer
    permission_classes = [IsSchoolAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'body', 'description']
    ordering_fields = ['name', 'category', 'status', 'created_at']
    ordering = ['name']

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by category
        category = self.request.query_params.get('category')
        if category:
            queryset = queryset.filter(category=category)

        # Filter by status
        status_filter = self.request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        # Filter by active status
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset

    @action(detail=False, methods=['get'])
    def approved(self, request):
        """Get only approved templates"""
        templates = self.get_queryset().filter(status='approved', is_active=True)
        serializer = WhatsAppTemplateSerializer(templates, many=True, context=self.get_serializer_context())
        return Response(serializer.data)


# ==============================================================================
# WHATSAPP MESSAGE VIEWSET
# ==============================================================================

class WhatsAppMessageViewSet(TenantScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """
    ViewSet for viewing WhatsApp message logs.
    Read-only for viewing delivery status and history.

    FR117: Delivery status tracking
    """
    queryset = WhatsAppMessage.objects.all()
    permission_classes = [IsSchoolAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['recipient_phone', 'recipient_name', 'whatsapp_message_id']
    ordering_fields = ['created_at', 'sent_at', 'delivered_at', 'status']
    ordering = ['-created_at']

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return WhatsAppMessageDetailSerializer
        return WhatsAppMessageListSerializer

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by status
        status_filter = self.request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        # Filter by message type
        message_type = self.request.query_params.get('message_type')
        if message_type:
            queryset = queryset.filter(message_type=message_type)

        # Filter by event type
        event_type = self.request.query_params.get('event_type')
        if event_type:
            queryset = queryset.filter(event_type=event_type)

        # Filter by phone number
        phone = self.request.query_params.get('phone')
        if phone:
            queryset = queryset.filter(recipient_phone__icontains=phone)

        # Filter by date range
        from_date = self.request.query_params.get('from_date')
        to_date = self.request.query_params.get('to_date')
        if from_date:
            queryset = queryset.filter(created_at__gte=from_date)
        if to_date:
            queryset = queryset.filter(created_at__lte=to_date)

        return queryset

    @action(detail=False, methods=['get'])
    def stats(self, request):
        """Get WhatsApp messaging statistics"""
        from django.db.models import Count, Q
        from datetime import timedelta

        now = timezone.now()
        today = now.date()
        week_ago = now - timedelta(days=7)
        month_ago = now - timedelta(days=30)

        messages = self.get_queryset().order_by()

        stats = {
            'total_messages': messages.count(),
            'today': messages.filter(created_at__date=today).count(),
            'this_week': messages.filter(created_at__gte=week_ago).count(),
            'this_month': messages.filter(created_at__gte=month_ago).count(),
            'by_status': dict(
                messages.values('status').annotate(
                    count=Count('id')
                ).values_list('status', 'count')
            ),
            'delivery_rate': self._calculate_delivery_rate(messages),
            'whatsapp_api_status': whatsapp_service.is_available()
        }

        return Response(stats)

    def _calculate_delivery_rate(self, messages):
        """Calculate delivery success rate"""
        total = messages.filter(status__in=['sent', 'delivered', 'read', 'failed']).count()
        if total == 0:
            return 0.0

        delivered = messages.filter(status__in=['delivered', 'read']).count()
        return round((delivered / total) * 100, 2)


# ==============================================================================
# WHATSAPP SEND MESSAGE VIEWSET
# ==============================================================================

class WhatsAppSendViewSet(viewsets.GenericViewSet):
    """
    ViewSet for sending WhatsApp messages.
    Admin only.

    FR114: Send WhatsApp notifications
    FR116: Media message support
    """
    permission_classes = [IsSchoolAdmin]

    def get_serializer_context(self):
        return {'request': self.request, 'view': self}

    @action(detail=False, methods=['post'])
    def template(self, request):
        """
        Send a WhatsApp template message

        POST /api/notifications/whatsapp/send/template/
        {
            "template_id": "uuid",
            "recipient_phone": "919876543210",
            "recipient_name": "John Doe",
            "parameters": ["John", "12/31/2025", "$100"],
            "event_type": "fee_reminder"
        }
        """
        serializer = SendWhatsAppTemplateSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)

        template_id = serializer.validated_data['template_id']
        recipient_phone = serializer.validated_data['recipient_phone']
        recipient_name = serializer.validated_data.get('recipient_name', '')
        parameters = serializer.validated_data.get('parameters', [])
        event_type = serializer.validated_data.get('event_type', '')
        metadata = serializer.validated_data.get('metadata', {})

        # Get template (own school only; the serializer already checked it)
        organization = require_organization(request)
        template = WhatsAppTemplate.all_objects.get(id=template_id, organization=organization)

        # Create message record
        message = WhatsAppMessage.objects.create(
            organization=organization,
            recipient_phone=recipient_phone,
            recipient_name=recipient_name,
            message_type='template',
            template=template,
            message_content=f"Template: {template.name}, Params: {parameters}",
            status='pending',
            event_type=event_type,
            metadata=metadata
        )

        # Convert parameters to WhatsApp format
        whatsapp_params = [
            {"type": "text", "text": str(param)}
            for param in parameters
        ]

        # Send via WhatsApp API
        result = whatsapp_service.send_template_message(
            to=recipient_phone,
            template_name=template.name,
            language_code=template.language_code,
            parameters=whatsapp_params if whatsapp_params else None
        )

        # Update message status
        if result.get('success'):
            message.mark_as_sent(
                whatsapp_message_id=result['message_id'],
                api_response=result.get('response', {})
            )
            return Response(
                WhatsAppMessageDetailSerializer(message).data,
                status=status.HTTP_200_OK
            )
        else:
            message.mark_as_failed(
                error_message=result.get('error', 'Unknown error'),
                error_code=result.get('error_code', '')
            )
            return Response(
                {
                    'error': result.get('error'),
                    'message': WhatsAppMessageDetailSerializer(message).data
                },
                status=status.HTTP_400_BAD_REQUEST
            )

    @action(detail=False, methods=['post'])
    def media(self, request):
        """
        Send a WhatsApp media message (image, video, document, audio)

        POST /api/notifications/whatsapp/send/media/
        {
            "recipient_phone": "919876543210",
            "media_type": "image",
            "media_url": "https://example.com/image.jpg",
            "caption": "Check this out!"
        }
        """
        serializer = SendWhatsAppMediaSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)

        recipient_phone = serializer.validated_data['recipient_phone']
        recipient_name = serializer.validated_data.get('recipient_name', '')
        media_type = serializer.validated_data['media_type']
        media_url = serializer.validated_data.get('media_url')
        media_id = serializer.validated_data.get('media_id')
        caption = serializer.validated_data.get('caption', '')
        filename = serializer.validated_data.get('filename', '')
        event_type = serializer.validated_data.get('event_type', '')
        metadata = serializer.validated_data.get('metadata', {})

        # Create message record
        message = WhatsAppMessage.objects.create(
            organization=require_organization(request),
            recipient_phone=recipient_phone,
            recipient_name=recipient_name,
            message_type=media_type,
            media_url=media_url or '',
            media_id=media_id or '',
            media_caption=caption,
            status='pending',
            event_type=event_type,
            metadata=metadata
        )

        # Send via WhatsApp API
        result = whatsapp_service.send_media_message(
            to=recipient_phone,
            media_type=media_type,
            media_url=media_url,
            media_id=media_id,
            caption=caption,
            filename=filename
        )

        # Update message status
        if result.get('success'):
            message.mark_as_sent(
                whatsapp_message_id=result['message_id'],
                api_response=result.get('response', {})
            )
            return Response(
                WhatsAppMessageDetailSerializer(message).data,
                status=status.HTTP_200_OK
            )
        else:
            message.mark_as_failed(
                error_message=result.get('error', 'Unknown error'),
                error_code=result.get('error_code', '')
            )
            return Response(
                {
                    'error': result.get('error'),
                    'message': WhatsAppMessageDetailSerializer(message).data
                },
                status=status.HTTP_400_BAD_REQUEST
            )

    @action(detail=False, methods=['post'])
    def bulk(self, request):
        """
        Send bulk WhatsApp template messages

        POST /api/notifications/whatsapp/send/bulk/
        {
            "template_id": "uuid",
            "recipients": [
                {"phone": "919876543210", "name": "John", "parameters": ["John", "100"]},
                {"phone": "919876543211", "name": "Jane", "parameters": ["Jane", "200"]}
            ],
            "event_type": "fee_reminder"
        }
        """
        serializer = SendBulkWhatsAppSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)

        template_id = serializer.validated_data['template_id']
        recipients = serializer.validated_data['recipients']
        event_type = serializer.validated_data.get('event_type', '')

        # Get template (own school only; the serializer already checked it)
        organization = require_organization(request)
        template = WhatsAppTemplate.all_objects.get(id=template_id, organization=organization)

        # Prepare bulk send
        results = []
        success_count = 0
        failed_count = 0

        for recipient in recipients:
            phone = recipient.get('phone')
            name = recipient.get('name', '')
            parameters = recipient.get('parameters', [])

            # Create message record
            message = WhatsAppMessage.objects.create(
                organization=organization,
                recipient_phone=phone,
                recipient_name=name,
                message_type='template',
                template=template,
                message_content=f"Template: {template.name}, Params: {parameters}",
                status='pending',
                event_type=event_type
            )

            # Convert parameters
            whatsapp_params = [
                {"type": "text", "text": str(param)}
                for param in parameters
            ]

            # Send
            result = whatsapp_service.send_template_message(
                to=phone,
                template_name=template.name,
                language_code=template.language_code,
                parameters=whatsapp_params if whatsapp_params else None
            )

            if result.get('success'):
                message.mark_as_sent(result['message_id'], result.get('response', {}))
                success_count += 1
                results.append({
                    'phone': phone,
                    'success': True,
                    'message_id': message.id
                })
            else:
                message.mark_as_failed(result.get('error', 'Unknown error'))
                failed_count += 1
                results.append({
                    'phone': phone,
                    'success': False,
                    'error': result.get('error')
                })

        return Response({
            'total': len(recipients),
            'success_count': success_count,
            'failed_count': failed_count,
            'results': results
        })


# ==============================================================================
# WHATSAPP WEBHOOK VIEW
# ==============================================================================

@method_decorator(csrf_exempt, name='dispatch')
class WhatsAppWebhookView(APIView):
    """
    Webhook endpoint for WhatsApp delivery status updates.
    FR117: Delivery status tracking

    Endpoint: POST /api/notifications/whatsapp/webhook/

    WhatsApp will send delivery status updates to this endpoint.
    """
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        """
        Webhook verification (required by WhatsApp)

        WhatsApp sends a GET request to verify the webhook URL. Fails closed
        when no verify token is configured.
        """
        mode = request.GET.get('hub.mode')
        token = request.GET.get('hub.verify_token')
        challenge = request.GET.get('hub.challenge')

        challenge_response = whatsapp_service.verify_webhook(mode, token, challenge)

        if challenge_response:
            return HttpResponse(challenge_response, content_type='text/plain')

        return HttpResponse('Verification failed', status=403)

    @staticmethod
    def _signature_valid(request, raw_body):
        """X-Hub-Signature-256 = 'sha256=' + HMAC-SHA256(app secret, raw body)."""
        secret = getattr(settings, 'WHATSAPP_APP_SECRET', '')
        if not secret:
            logger.error("WHATSAPP_APP_SECRET is not configured; rejecting webhook")
            return False
        header = request.META.get('HTTP_X_HUB_SIGNATURE_256', '')
        if not header.startswith('sha256='):
            return False
        expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, header[len('sha256='):])

    def post(self, request):
        """
        Handle incoming webhook notifications

        WhatsApp sends delivery status updates and incoming messages here.
        Requests without a valid signature are rejected.
        """
        raw_body = request.body  # read before request.data touches the stream
        if not self._signature_valid(request, raw_body):
            return Response({'error': 'Invalid signature'}, status=status.HTTP_403_FORBIDDEN)

        try:
            payload = json.loads(raw_body or b'{}')
        except ValueError:
            return Response({'error': 'Invalid JSON'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(payload, dict):
            return Response({'error': 'Invalid JSON'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            events = whatsapp_service.parse_webhook_notification(payload)

            for event in events:
                if event['type'] == 'status':
                    # Update message status
                    self._update_message_status(event)
                elif event['type'] == 'message':
                    # Handle incoming message (optional)
                    logger.info("Received incoming WhatsApp message %s", event.get('message_id'))

            return Response({'status': 'ok'}, status=status.HTTP_200_OK)

        except Exception:
            logger.exception("WhatsApp webhook processing failed")
            return Response({'error': 'Processing failed'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _update_message_status(self, event):
        """Update message status based on webhook event"""
        message_id = event.get('message_id')
        new_status = event.get('status')

        try:
            message = WhatsAppMessage.all_objects.get(whatsapp_message_id=message_id)

            if new_status == 'sent':
                message.mark_as_sent(message_id)
            elif new_status == 'delivered':
                message.mark_as_delivered()
            elif new_status == 'read':
                message.mark_as_read()
            elif new_status == 'failed':
                errors = event.get('errors', [])
                error_message = errors[0].get('message', 'Unknown error') if errors else 'Unknown error'
                error_code = errors[0].get('code', '') if errors else ''
                message.mark_as_failed(error_message, error_code)

            logger.info(f"Updated WhatsApp message {message_id} status to {new_status}")

        except WhatsAppMessage.DoesNotExist:
            logger.warning("WhatsApp message not found: %s", message_id)
        except WhatsAppMessage.MultipleObjectsReturned:
            logger.warning("Duplicate WhatsApp message id: %s", message_id)
        except Exception:
            logger.exception("Error updating message status")


# ==============================================================================
# HELPER FUNCTIONS FOR INTEGRATION POINTS
# ==============================================================================

def send_fee_reminder_whatsapp(student, parent_phone, amount, due_date):
    """
    Helper function to send fee reminder via WhatsApp
    Integration point for fee management system.

    Not called by the scheduled reminders: fees/reminders.py is the single
    reminder path (in-app + push, SMS/email recorded). Hook WhatsApp in there
    as another channel once a WhatsApp provider is live.
    """
    try:
        template = WhatsAppTemplate.all_objects.get(
            organization=student.organization,
            name='fee_reminder',
            status='approved',
            is_active=True
        )

        message = WhatsAppMessage.objects.create(
            organization=student.organization,
            recipient_phone=parent_phone,
            recipient_name=student.parent_name if hasattr(student, 'parent_name') else '',
            message_type='template',
            template=template,
            status='pending',
            event_type='fee_reminder',
            metadata={
                'student_id': str(student.id),
                'amount': str(amount),
                'due_date': str(due_date)
            }
        )

        parameters = [
            {"type": "text", "text": student.get_full_name()},
            {"type": "text", "text": str(amount)},
            {"type": "text", "text": due_date.strftime('%Y-%m-%d')}
        ]

        result = whatsapp_service.send_template_message(
            to=parent_phone,
            template_name=template.name,
            language_code=template.language_code,
            parameters=parameters
        )

        if result.get('success'):
            message.mark_as_sent(result['message_id'], result.get('response'))
            return True
        else:
            message.mark_as_failed(result.get('error', 'Unknown error'))
            return False

    except Exception as e:
        logger.error(f"Error sending fee reminder WhatsApp: {e}")
        return False


def send_attendance_alert_whatsapp(student, parent_phone, date):
    """
    Helper function to send attendance alert via WhatsApp
    Integration point for attendance system
    """
    try:
        template = WhatsAppTemplate.all_objects.get(
            organization=student.organization,
            name='attendance_alert',
            status='approved',
            is_active=True
        )

        message = WhatsAppMessage.objects.create(
            organization=student.organization,
            recipient_phone=parent_phone,
            recipient_name=student.parent_name if hasattr(student, 'parent_name') else '',
            message_type='template',
            template=template,
            status='pending',
            event_type='attendance_alert',
            metadata={
                'student_id': str(student.id),
                'date': str(date)
            }
        )

        parameters = [
            {"type": "text", "text": student.get_full_name()},
            {"type": "text", "text": date.strftime('%Y-%m-%d')}
        ]

        result = whatsapp_service.send_template_message(
            to=parent_phone,
            template_name=template.name,
            language_code=template.language_code,
            parameters=parameters
        )

        if result.get('success'):
            message.mark_as_sent(result['message_id'], result.get('response'))
            return True
        else:
            message.mark_as_failed(result.get('error', 'Unknown error'))
            return False

    except Exception as e:
        logger.error(f"Error sending attendance alert WhatsApp: {e}")
        return False
