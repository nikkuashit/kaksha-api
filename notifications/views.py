"""
Notifications Views

API endpoints for notifications, preferences, and templates.
"""

from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models
from django.db.models import Q, Count

from .models import (
    NotificationTemplate,
    NotificationPreference,
    Notification,
    NotificationBatch,
    DeviceToken,
)
from .serializers import (
    NotificationTemplateSerializer,
    NotificationPreferenceSerializer,
    NotificationPreferenceUpdateSerializer,
    NotificationListSerializer,
    NotificationDetailSerializer,
    NotificationMarkReadSerializer,
    NotificationBatchListSerializer,
    NotificationBatchDetailSerializer,
    NotificationBatchCreateSerializer,
    DeviceTokenSerializer,
    DeviceTokenRegisterSerializer,
    DeviceTokenUnregisterSerializer,
    TopicSubscriptionSerializer,
    SendPushNotificationSerializer,
)
from .fcm_service import FCMService
from accounts.permissions import IsSchoolAdmin, get_role, is_school_admin
from tenants.mixins import (
    TenantScopedViewSetMixin, require_organization, scope_by_organization,
)
from . import targets
from fees.access import linked_students


# ==============================================================================
# NOTIFICATION TEMPLATE VIEWS
# ==============================================================================

class NotificationTemplateViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing notification templates.
    Admin only for write operations.
    """
    queryset = NotificationTemplate.objects.all()
    serializer_class = NotificationTemplateSerializer
    permission_classes = [IsSchoolAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'subject', 'body']
    ordering_fields = ['event_type', 'channel', 'name']
    ordering = ['event_type', 'channel']

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by event_type
        event_type = self.request.query_params.get('event_type')
        if event_type:
            queryset = queryset.filter(event_type=event_type)

        # Filter by channel
        channel = self.request.query_params.get('channel')
        if channel:
            queryset = queryset.filter(channel=channel)

        # Filter by active status
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        return queryset


# ==============================================================================
# NOTIFICATION PREFERENCE VIEWS
# ==============================================================================

class NotificationPreferenceViewSet(viewsets.GenericViewSet):
    """
    ViewSet for managing user notification preferences.
    Each user can only access their own preferences.
    """
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        if self.action in ['update', 'partial_update']:
            return NotificationPreferenceUpdateSerializer
        return NotificationPreferenceSerializer

    @action(detail=False, methods=['get'])
    def me(self, request):
        """Get current user's notification preferences"""
        preference, created = NotificationPreference.objects.get_or_create(
            user=request.user
        )
        serializer = NotificationPreferenceSerializer(preference)
        return Response(serializer.data)

    @action(detail=False, methods=['put', 'patch'])
    def update_preferences(self, request):
        """Update current user's notification preferences"""
        preference, created = NotificationPreference.objects.get_or_create(
            user=request.user
        )

        partial = request.method == 'PATCH'
        serializer = NotificationPreferenceUpdateSerializer(
            preference,
            data=request.data,
            partial=partial
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(NotificationPreferenceSerializer(preference).data)


# ==============================================================================
# NOTIFICATION VIEWS
# ==============================================================================

class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    """
    ViewSet for viewing and managing notifications.
    Users can only see their own notifications.
    """
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['created_at', 'read_at', 'priority']
    ordering = ['-created_at']

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return NotificationDetailSerializer
        return NotificationListSerializer

    def get_queryset(self):
        queryset = Notification.objects.filter(user=self.request.user)

        # Filter by channel
        channel = self.request.query_params.get('channel')
        if channel:
            queryset = queryset.filter(channel=channel)

        # Filter by status
        status_filter = self.request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        # Filter by read status
        is_read = self.request.query_params.get('is_read')
        if is_read is not None:
            if is_read.lower() == 'true':
                queryset = queryset.filter(read_at__isnull=False)
            else:
                queryset = queryset.filter(read_at__isnull=True)

        # Filter by event_type
        event_type = self.request.query_params.get('event_type')
        if event_type:
            queryset = queryset.filter(event_type=event_type)

        # Filter by priority
        priority = self.request.query_params.get('priority')
        if priority:
            queryset = queryset.filter(priority=priority)

        # Limit to in_app channel for default polling
        in_app_only = self.request.query_params.get('in_app_only')
        if in_app_only == 'true':
            queryset = queryset.filter(channel='in_app')

        return queryset

    @action(detail=True, methods=['post'])
    def mark_read(self, request, pk=None):
        """Mark a single notification as read"""
        notification = self.get_object()
        notification.mark_as_read()
        return Response(NotificationDetailSerializer(notification).data)

    @action(detail=False, methods=['post'])
    def mark_all_read(self, request):
        """Mark multiple or all notifications as read"""
        serializer = NotificationMarkReadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        notification_ids = serializer.validated_data.get('notification_ids', [])

        queryset = Notification.objects.filter(
            user=request.user,
            read_at__isnull=True
        )

        if notification_ids:
            queryset = queryset.filter(id__in=notification_ids)

        count = queryset.update(
            status='read',
            read_at=timezone.now()
        )

        return Response({'marked_read': count})

    @action(detail=False, methods=['get'])
    def unread_count(self, request):
        """Get count of unread notifications"""
        count = Notification.objects.filter(
            user=request.user,
            read_at__isnull=True,
            channel='in_app'
        ).count()
        return Response({'unread_count': count})

    @action(detail=False, methods=['get'])
    def summary(self, request):
        """Get notification summary for dashboard"""
        user = request.user

        # Get counts by status
        queryset = Notification.objects.filter(user=user, channel='in_app')

        summary = {
            'total': queryset.count(),
            'unread': queryset.filter(read_at__isnull=True).count(),
            'today': queryset.filter(
                created_at__date=timezone.now().date()
            ).count(),
            'by_priority': {
                'urgent': queryset.filter(priority='urgent', read_at__isnull=True).count(),
                'high': queryset.filter(priority='high', read_at__isnull=True).count(),
                'normal': queryset.filter(priority='normal', read_at__isnull=True).count(),
                'low': queryset.filter(priority='low', read_at__isnull=True).count(),
            }
        }

        # Get recent unread notifications (for quick preview)
        recent_unread = queryset.filter(
            read_at__isnull=True
        ).order_by('-created_at')[:5]

        summary['recent_unread'] = NotificationListSerializer(
            recent_unread,
            many=True
        ).data

        return Response(summary)

    @action(detail=False, methods=['delete'])
    def clear_all(self, request):
        """Delete all read notifications"""
        count = Notification.objects.filter(
            user=request.user,
            read_at__isnull=False
        ).delete()[0]

        return Response({'deleted': count})


# ==============================================================================
# NOTIFICATION BATCH VIEWS
# ==============================================================================

class NotificationBatchViewSet(TenantScopedViewSetMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing notification batches.
    Admin only.
    """
    queryset = NotificationBatch.objects.all()
    permission_classes = [IsSchoolAdmin]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'title', 'body']
    ordering_fields = ['created_at', 'scheduled_for', 'status']
    ordering = ['-created_at']

    def get_serializer_class(self):
        if self.action == 'create':
            return NotificationBatchCreateSerializer
        if self.action in ['retrieve', 'update', 'partial_update']:
            return NotificationBatchDetailSerializer
        return NotificationBatchListSerializer

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by status
        status_filter = self.request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        # Filter by channel
        channel = self.request.query_params.get('channel')
        if channel:
            queryset = queryset.filter(channel=channel)

        return queryset

    @action(detail=True, methods=['post'])
    def send(self, request, pk=None):
        """Send a batch notification"""
        batch = self.get_object()

        if batch.status not in ['draft', 'scheduled']:
            return Response(
                {'error': f'Cannot send batch with status: {batch.status}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Start processing
        batch.status = 'processing'
        batch.started_at = timezone.now()
        batch.save()

        # TODO: Implement actual batch sending logic
        # For now, just mark as completed
        batch.status = 'completed'
        batch.completed_at = timezone.now()
        batch.save()

        return Response(NotificationBatchDetailSerializer(batch).data)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Cancel a scheduled batch"""
        batch = self.get_object()

        if batch.status != 'scheduled':
            return Response(
                {'error': 'Only scheduled batches can be cancelled'},
                status=status.HTTP_400_BAD_REQUEST
            )

        batch.status = 'draft'
        batch.scheduled_for = None
        batch.save()

        return Response(NotificationBatchDetailSerializer(batch).data)


# ==============================================================================
# DEVICE TOKEN VIEWS (FCM Push Notifications)
# ==============================================================================

class DeviceTokenViewSet(viewsets.GenericViewSet):
    """
    ViewSet for managing FCM device tokens.
    Handles device registration, unregistration, and topic subscriptions.

    FR53-FR58: Push notification device management
    """
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        if self.action == 'register':
            return DeviceTokenRegisterSerializer
        if self.action == 'unregister':
            return DeviceTokenUnregisterSerializer
        if self.action == 'topic':
            return TopicSubscriptionSerializer
        return DeviceTokenSerializer

    @action(detail=False, methods=['get'])
    def my_devices(self, request):
        """Get all device tokens for the current user"""
        tokens = DeviceToken.objects.filter(user=request.user, is_active=True)
        serializer = DeviceTokenSerializer(tokens, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['post'])
    def register(self, request):
        """
        Register a new device token for push notifications.

        Called when:
        - App is installed and user logs in
        - FCM token is refreshed
        """
        serializer = DeviceTokenRegisterSerializer(
            data=request.data,
            context={'request': request}
        )
        serializer.is_valid(raise_exception=True)
        device_token = serializer.save()

        # Auto-subscribe to default topics based on user role
        self._auto_subscribe_topics(device_token)

        return Response(
            DeviceTokenSerializer(device_token).data,
            status=status.HTTP_201_CREATED
        )

    @action(detail=False, methods=['post'])
    def unregister(self, request):
        """
        Unregister a device token (e.g., on logout).
        """
        serializer = DeviceTokenUnregisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        token = serializer.validated_data['token']

        try:
            device_token = DeviceToken.objects.get(
                token=token,
                user=request.user
            )
            # Unsubscribe from all topics before deleting
            organization = self._organization(request)
            for topic in device_token.subscribed_topics:
                FCMService.unsubscribe_from_topic(
                    [token], targets.scoped_topic(organization, topic)
                )

            device_token.delete()
            return Response({'message': 'Device token unregistered successfully'})

        except DeviceToken.DoesNotExist:
            return Response(
                {'error': 'Device token not found'},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=False, methods=['post'])
    def topic(self, request):
        """
        Subscribe or unsubscribe from an FCM topic.

        Topics are used for:
        - all_parents: All parent users
        - class_{class_id}: Parents of students in a specific class
        - announcements: General school announcements
        """
        serializer = TopicSubscriptionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        topic = serializer.validated_data['topic']
        action = serializer.validated_data['action']

        # Subscribing is limited by role (a parent must not join the staff
        # or admin topics, or another child's class). Unsubscribing is free.
        if action == 'subscribe' and topic not in targets.allowed_topics_for(request.user):
            return Response(
                {'error': 'You are not allowed to subscribe to this topic'},
                status=status.HTTP_403_FORBIDDEN
            )
        fcm_topic = targets.scoped_topic(self._organization(request), topic)

        # Get user's active device tokens
        tokens = list(
            DeviceToken.objects.filter(
                user=request.user,
                is_active=True
            ).values_list('token', flat=True)
        )

        if not tokens:
            return Response(
                {'error': 'No active device tokens found'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if action == 'subscribe':
            result = FCMService.subscribe_to_topic(tokens, fcm_topic)
            if result.get('success_count', 0) > 0:
                # Update subscribed_topics in database
                for dt in DeviceToken.objects.filter(user=request.user, is_active=True):
                    if topic not in dt.subscribed_topics:
                        dt.subscribed_topics = [*dt.subscribed_topics, topic]
                        dt.save(update_fields=['subscribed_topics'])
        else:
            result = FCMService.unsubscribe_from_topic(tokens, fcm_topic)
            if result.get('success_count', 0) > 0:
                # Remove from subscribed_topics
                for dt in DeviceToken.objects.filter(user=request.user, is_active=True):
                    if topic in dt.subscribed_topics:
                        dt.subscribed_topics.remove(topic)
                        dt.save(update_fields=['subscribed_topics'])

        return Response({
            'topic': topic,
            'action': action,
            'success_count': result.get('success_count', 0),
            'failure_count': result.get('failure_count', 0)
        })

    @action(detail=False, methods=['get'])
    def fcm_status(self, request):
        """Check if FCM service is available"""
        return Response({
            'fcm_available': FCMService.is_available(),
            'user_devices': DeviceToken.objects.filter(
                user=request.user,
                is_active=True
            ).count()
        })

    @staticmethod
    def _organization(request):
        profile = getattr(request.user, 'profile', None)
        return getattr(request, 'organization', None) or getattr(profile, 'organization', None)

    def _auto_subscribe_topics(self, device_token):
        """Auto-subscribe device to relevant topics based on user role"""
        user = device_token.user
        topics = []
        profile = getattr(user, 'profile', None)
        organization = getattr(profile, 'organization', None)

        # Get user profile and role
        if profile is not None:
            role = profile.role

            if role == 'parent':
                topics.append('all_parents')
                # Class topics for each child's current section
                topics.extend(targets.parent_class_topics(user))

            elif role in ['school_admin', 'school_staff']:
                topics.append('staff')
                topics.append('announcements')

            elif role == 'super_admin':
                topics.append('admin')
                topics.append('announcements')

        # Subscribe to topics
        if topics and FCMService.is_available():
            for topic in topics:
                result = FCMService.subscribe_to_topic(
                    [device_token.token], targets.scoped_topic(organization, topic)
                )
                if result.get('success_count', 0) > 0:
                    if topic not in device_token.subscribed_topics:
                        device_token.subscribed_topics.append(topic)

            device_token.save(update_fields=['subscribed_topics'])


# ==============================================================================
# PUSH NOTIFICATION ADMIN VIEWS
# ==============================================================================

class PushNotificationAdminViewSet(viewsets.GenericViewSet):
    """
    Admin endpoints for sending push notifications.

    FR56: Admin can send announcements to all parents or specific classes
    """
    permission_classes = [IsSchoolAdmin]
    serializer_class = SendPushNotificationSerializer

    @action(detail=False, methods=['post'])
    def send(self, request):
        """
        Send push notification to specified targets.

        Targets can be:
        - user_ids: List of specific user IDs
        - topic: FCM topic name
        - role: User role (sends to all users with that role)
        - class_id: Class UUID (sends to all parents of students in that class)
        """
        serializer = SendPushNotificationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        organization = require_organization(request)
        data = serializer.validated_data
        title = data['title']
        body = data['body']
        extra_data = data.get('data', {})
        priority = data.get('priority', 'high')

        results = {
            'sent_to_topic': None,
            'sent_to_devices': None,
            'errors': []
        }

        from accounts.models import UserProfile

        # Send to topic
        if data.get('topic'):
            result = FCMService.send_to_topic(
                topic=targets.scoped_topic(organization, data['topic']),
                title=title,
                body=body,
                data=extra_data,
                priority=priority
            )
            results['sent_to_topic'] = result

        # Send to specific users
        if data.get('user_ids'):
            # only users of the admin's own school
            school_user_ids = UserProfile.objects.filter(
                user_id__in=data['user_ids'], organization=organization
            ).values_list('user_id', flat=True)
            device_tokens = list(
                DeviceToken.objects.filter(
                    user_id__in=school_user_ids,
                    is_active=True
                ).values_list('token', flat=True)
            )

            if device_tokens:
                result = FCMService.send_to_multiple_devices(
                    device_tokens=device_tokens,
                    title=title,
                    body=body,
                    data=extra_data,
                    priority=priority
                )
                results['sent_to_devices'] = result
            else:
                results['errors'].append('No active devices found for specified users')

        # Send by role
        if data.get('role'):
            user_ids = UserProfile.objects.filter(
                role=data['role'], organization=organization
            ).values_list('user_id', flat=True)

            device_tokens = list(
                DeviceToken.objects.filter(
                    user_id__in=user_ids,
                    is_active=True
                ).values_list('token', flat=True)
            )

            if device_tokens:
                result = FCMService.send_to_multiple_devices(
                    device_tokens=device_tokens,
                    title=title,
                    body=body,
                    data=extra_data,
                    priority=priority
                )
                results['sent_to_devices'] = result
            else:
                results['errors'].append(f'No active devices found for role: {data["role"]}')

        # Send by class (to parents)
        if data.get('class_id'):
            from academics.models import Student

            # Students of this school in the section (the "class")
            students = Student.all_objects.filter(
                current_section_id=data['class_id'], organization=organization
            )

            # Parents linked to those students (Parent -> StudentParent -> Student)
            parent_user_ids = targets.parent_user_ids_of_students(students)

            device_tokens = list(
                DeviceToken.objects.filter(
                    user_id__in=parent_user_ids,
                    is_active=True
                ).values_list('token', flat=True)
            )

            if device_tokens:
                result = FCMService.send_to_multiple_devices(
                    device_tokens=device_tokens,
                    title=title,
                    body=body,
                    data=extra_data,
                    priority=priority
                )
                results['sent_to_devices'] = result
            else:
                results['errors'].append('No active devices found for parents of this class')

        # Log the notification
        from .models import create_notification
        # Create in-app notification record for tracking
        Notification.objects.create(
            user=request.user,
            title=f"[Admin] {title}",
            body=f"Sent push notification: {body}",
            channel='in_app',
            event_type='system_alert',
            status='sent',
            sent_at=timezone.now(),
            metadata={
                'push_results': {
                    'topic': results.get('sent_to_topic'),
                    'devices': results.get('sent_to_devices'),
                },
                'targets': {
                    'topic': data.get('topic'),
                    'user_ids': data.get('user_ids'),
                    'role': data.get('role'),
                    'class_id': str(data['class_id']) if data.get('class_id') else None,
                }
            }
        )

        return Response(results)

    @action(detail=False, methods=['get'])
    def stats(self, request):
        """Get push notification statistics"""
        organization = require_organization(request)
        devices = DeviceToken.objects.filter(
            is_active=True, user__profile__organization=organization
        )
        total_devices = devices.count()
        devices_by_platform = devices.values('platform').annotate(count=Count('id'))

        return Response({
            'total_active_devices': total_devices,
            'by_platform': {
                item['platform']: item['count']
                for item in devices_by_platform
            },
            'fcm_available': FCMService.is_available()
        })


# ==============================================================================
# BUS NOTIFICATION PREFERENCES (FR104)
# ==============================================================================

class BusNotificationPreferenceViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing bus tracking notification preferences (FR104)

    Parents can configure when they want to be notified about bus movements.

    List and retrieve: GET /api/notifications/bus-preferences/
    Create: POST /api/notifications/bus-preferences/
    Update: PUT/PATCH /api/notifications/bus-preferences/{id}/
    Delete: DELETE /api/notifications/bus-preferences/{id}/
    """
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['created_at']
    ordering = ['-created_at']

    def get_queryset(self):
        from .models import BusNotificationPreference

        # Users can only see their own preferences; school admins see their
        # own school's.
        user = self.request.user
        queryset = BusNotificationPreference.objects.filter(user=user)
        if is_school_admin(user):
            queryset = scope_by_organization(
                BusNotificationPreference.objects.all(), self.request, 'user__profile__organization'
            )

        # Filter by student if specified
        student_id = self.request.query_params.get('student')
        if student_id:
            queryset = queryset.filter(student_id=student_id)

        return queryset.select_related('user', 'student')

    def get_serializer_class(self):
        from .serializers import (
            BusNotificationPreferenceSerializer,
            BusNotificationPreferenceUpdateSerializer
        )

        if self.action in ['update', 'partial_update']:
            return BusNotificationPreferenceUpdateSerializer
        return BusNotificationPreferenceSerializer

    def perform_create(self, serializer):
        """Auto-set user to current user"""
        serializer.save(user=self.request.user)

    @action(detail=False, methods=['get'])
    def my_preferences(self, request):
        """Get all bus notification preferences for current user"""
        from .models import BusNotificationPreference
        from .serializers import BusNotificationPreferenceSerializer

        preferences = BusNotificationPreference.objects.filter(
            user=request.user
        ).select_related('student')

        serializer = BusNotificationPreferenceSerializer(preferences, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['post'])
    def set_default(self, request):
        """
        Create or update default bus notification preference (no specific student)

        POST /api/notifications/bus-preferences/set_default/
        Body: { "notify_on_arrival": true, "notify_on_departure": false, ... }
        """
        from .models import BusNotificationPreference
        from .serializers import BusNotificationPreferenceUpdateSerializer

        # Get or create default preference (student=None)
        preference, created = BusNotificationPreference.objects.get_or_create(
            user=request.user,
            student=None
        )

        serializer = BusNotificationPreferenceUpdateSerializer(
            preference,
            data={k: v for k, v in request.data.items() if k != 'student'},
            partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        from .serializers import BusNotificationPreferenceSerializer
        return Response({
            'message': 'Default bus notification preference updated',
            'preference': BusNotificationPreferenceSerializer(preference).data
        })

    @action(detail=False, methods=['post'])
    def set_for_student(self, request):
        """
        Create or update bus notification preference for specific student

        POST /api/notifications/bus-preferences/set_for_student/
        Body: { "student": "uuid", "notify_on_arrival": true, ... }
        """
        from .models import BusNotificationPreference
        from .serializers import BusNotificationPreferenceUpdateSerializer
        from academics.models import Student

        student_id = request.data.get('student')
        if not student_id:
            return Response(
                {'detail': 'student field is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Verify the student exists (in this school) and the user has access
        try:
            student = scope_by_organization(
                Student.all_objects.all(), request
            ).get(id=student_id)
        except (Student.DoesNotExist, DjangoValidationError, ValueError):
            return Response(
                {'detail': 'Student not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Parents/students: only their own child / themselves
        if get_role(request.user) in ('parent', 'student'):
            if not linked_students(request.user).filter(pk=student.pk).exists():
                return Response(
                    {'detail': 'You do not have access to this student'},
                    status=status.HTTP_403_FORBIDDEN
                )

        # Get or create preference for this student
        preference, created = BusNotificationPreference.objects.get_or_create(
            user=request.user,
            student=student
        )

        serializer = BusNotificationPreferenceUpdateSerializer(
            preference,
            data=request.data,
            partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        from .serializers import BusNotificationPreferenceSerializer
        return Response({
            'message': f'Bus notification preference updated for {student.full_name}',
            'preference': BusNotificationPreferenceSerializer(preference).data
        })
