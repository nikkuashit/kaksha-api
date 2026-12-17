"""
Communications ViewSets

ViewSets for announcements, circulars, messages, SMS logs, email logs, and PTM system.
"""

from tenants.mixins import (
    FeatureGatedViewSetMixin, TenantScopedViewSetMixin, require_organization, ensure_same_organization,
)
from accounts.permissions import IsSchoolAdmin, IsStaffOrAdmin, is_school_admin, is_staff_or_admin
from rest_framework.exceptions import ValidationError as DRFValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from datetime import datetime, timedelta
from django.db.models import Q
from django.utils import timezone
from django.contrib.auth.models import User
from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView
from django.db.models import Count, F

from tenants.permissions import HasFeature

from . import attachments
from .models import (
    Announcement, Circular, CircularAcknowledgment, Message, SMSLog, EmailLog,
    PTMEvent, PTMSlot, PTMBooking
)
from .serializers import (
    AnnouncementSerializer, AnnouncementListSerializer,
    CircularSerializer, CircularListSerializer, CircularAcknowledgmentSerializer,
    MessageSerializer, MessageListSerializer, MessageThreadSerializer,
    SMSLogSerializer, SMSLogListSerializer, BulkSMSSerializer, SendSMSSerializer,
    EmailLogSerializer, EmailLogListSerializer, BulkEmailSerializer, SendEmailSerializer,
    PTMEventSerializer, PTMEventListSerializer,
    PTMSlotSerializer, PTMSlotListSerializer,
    PTMBookingSerializer, PTMBookingListSerializer,
    BulkSlotCreateSerializer,
)


# UserProfile.role -> target_audience value used by announcements/circulars
_AUDIENCE_FOR_ROLE = {
    'parent': 'parents', 'student': 'students',
    'school_staff': 'staff', 'school_admin': 'staff',
}


def _audience_user_ids(organization, target_audience, grades=None):
    """User ids of ONE school's users covered by a target_audience."""
    from accounts.models import UserProfile
    if organization is None:
        return []
    qs = UserProfile.objects.filter(organization=organization)
    if target_audience == 'specific_grades':
        from academics.models import Student
        from notifications.targets import parent_user_ids_of_students
        students = Student.objects.filter(
            organization=organization, current_section__grade__in=list(grades or []))
        ids = set(parent_user_ids_of_students(students))
        ids.update(qs.filter(student_record__in=students).values_list('user_id', flat=True))
        return list(ids)
    roles = {'staff': ['school_admin', 'school_staff'], 'parents': ['parent'],
             'students': ['student']}.get(target_audience)
    if roles:
        qs = qs.filter(role__in=roles)
    return list(qs.values_list('user_id', flat=True))


def _push_published(obj, kind, title, body, grades=None, skip_parents=False):
    """In-app notification + push to the audience, once per object. Never raises.
    ``skip_parents``: the notification hub already notified the guardians (no duplicate legacy notice)."""
    try:
        from notifications.models import Notification
        from notifications.push import notify_and_push
        model = f'communications.{kind}'
        if Notification.objects.filter(related_model=model, related_object_id=obj.pk).exists():
            return
        ids = _audience_user_ids(obj.organization, obj.target_audience, grades)
        if obj.created_by_id:
            ids = [i for i in ids if i != obj.created_by_id]
        if skip_parents and ids:
            from accounts.models import UserProfile
            parents = set(UserProfile.objects.filter(
                organization=obj.organization, user_id__in=ids, role='parent').values_list('user_id', flat=True))
            ids = [i for i in ids if i not in parents]
        notify_and_push(ids, obj.organization, title, body,
                        event_type=f'{kind.lower()}_published',
                        related_model=model, related_object_id=obj.pk)
    except Exception:
        import logging
        logging.getLogger(__name__).exception('publish push failed')


# ==============================================================================
# ANNOUNCEMENT VIEWSET
# ==============================================================================

class AnnouncementViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'communications'
    """
    ViewSet for Announcements

    list: Get all announcements (filtered for non-staff)
    retrieve: Get a specific announcement
    create: Create new announcement (admin only)
    update/partial_update: Update announcement (admin only)
    destroy: Delete announcement (admin only)

    Custom actions:
    - publish: Publish an announcement
    - unpublish: Unpublish an announcement
    - my_announcements: Get announcements targeted to current user
    """
    queryset = Announcement.all_objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['title', 'content']
    ordering_fields = ['publish_date', 'created_at', 'priority']
    ordering = ['-publish_date', '-created_at']

    def get_serializer_class(self):
        """Use list serializer for list action"""
        if self.action == 'list':
            return AnnouncementListSerializer
        return AnnouncementSerializer

    def get_permissions(self):
        """
        Admin/staff only for create/update/delete
        Authenticated users for read
        """
        if self.action in ['create', 'update', 'partial_update', 'destroy', 'publish', 'unpublish']:
            self.permission_classes = [IsSchoolAdmin]
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()

    def get_queryset(self):
        """Filter announcements based on user role and query params"""
        queryset = super().get_queryset().prefetch_related('files')

        # Admins see all
        if is_school_admin(self.request.user):
            # Filter by is_published query param
            is_published = self.request.query_params.get('is_published')
            if is_published is not None:
                queryset = queryset.filter(is_published=is_published.lower() == 'true')
        else:
            # Non-admins see only published, non-expired announcements
            now = timezone.now()
            queryset = queryset.filter(
                is_published=True,
                publish_date__lte=now
            ).filter(
                Q(expiry_date__isnull=True) | Q(expiry_date__gte=now)
            )

        # Filter by announcement type
        announcement_type = self.request.query_params.get('announcement_type')
        if announcement_type:
            queryset = queryset.filter(announcement_type=announcement_type)

        # Filter by priority
        priority = self.request.query_params.get('priority')
        if priority:
            queryset = queryset.filter(priority=priority)

        # Filter by target audience
        target_audience = self.request.query_params.get('target_audience')
        if target_audience:
            queryset = queryset.filter(target_audience=target_audience)

        return queryset

    def perform_create(self, serializer):
        """Set created_by to current user (and the school); accept `files` too"""
        files = self.request.FILES.getlist('files')
        if files:
            attachments.validate_files(None, files)
        announcement = serializer.save(
            created_by=self.request.user, organization=require_organization(self.request))
        if files:
            attachments.create_attachments(announcement, files)
        if announcement.is_published:
            _push_published(announcement, 'Announcement', announcement.title,
                            announcement.content[:200], announcement.target_grades.all())

    def perform_update(self, serializer):
        files = self.request.FILES.getlist('files')
        if files:
            attachments.validate_files(serializer.instance, files)
        announcement = serializer.save()
        if files:
            attachments.create_attachments(announcement, files)

    @staticmethod
    def _can_manage_attachments(user, announcement):
        return is_school_admin(user) or announcement.created_by_id == user.id

    @action(detail=True, methods=['post'], url_path='attachments',
            parser_classes=[MultiPartParser, FormParser])
    def add_attachments(self, request, pk=None):
        """Add one or more files (multipart field `files`). Author or school admin."""
        announcement = self.get_object()
        if not self._can_manage_attachments(request.user, announcement):
            return Response({'error': 'Only the author or a school admin can add attachments'},
                            status=status.HTTP_403_FORBIDDEN)
        files = request.FILES.getlist('files')
        attachments.validate_files(announcement, files)
        attachments.create_attachments(announcement, files)
        announcement = Announcement.all_objects.prefetch_related('files').get(pk=announcement.pk)
        return Response(self.get_serializer(announcement).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['delete'], url_path=r'attachments/(?P<attachment_id>[0-9a-f-]+)')
    def remove_attachment(self, request, pk=None, attachment_id=None):
        """Remove one attachment. Author or school admin."""
        announcement = self.get_object()
        if not self._can_manage_attachments(request.user, announcement):
            return Response({'error': 'Only the author or a school admin can remove attachments'},
                            status=status.HTTP_403_FORBIDDEN)
        att = announcement.files.filter(pk=attachment_id).first()
        if att is None:
            return Response({'error': 'Attachment not found'}, status=status.HTTP_404_NOT_FOUND)
        att.file.delete(save=False)
        att.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        """Publish an announcement"""
        announcement = self.get_object()
        announcement.is_published = True
        if not announcement.publish_date:
            announcement.publish_date = timezone.now()
        announcement.save()
        _push_published(announcement, 'Announcement', announcement.title,
                        announcement.content[:200], announcement.target_grades.all())
        serializer = self.get_serializer(announcement)
        return Response(serializer.data)

    def retrieve(self, request, *args, **kwargs):
        """Count a view (not the author's own)."""
        instance = self.get_object()
        if instance.created_by_id != request.user.id:
            Announcement.all_objects.filter(pk=instance.pk).update(view_count=F('view_count') + 1)
            instance.refresh_from_db(fields=['view_count'])
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=['post'])
    def unpublish(self, request, pk=None):
        """Unpublish an announcement"""
        announcement = self.get_object()
        announcement.is_published = False
        announcement.save()
        serializer = self.get_serializer(announcement)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def my_announcements(self, request):
        """
        Get announcements targeted to current user
        Filters based on user role and student grade
        """
        user = request.user
        queryset = self.get_queryset()

        # Determine user role
        user_profile = getattr(user, 'profile', None)
        if not user_profile:
            return Response([])

        role = user_profile.role

        # Filter announcements by target audience
        filtered = queryset.filter(
            Q(target_audience='all') |
            Q(target_audience=_AUDIENCE_FOR_ROLE.get(role, role))
        )

        # If user is student, also filter by grade
        if role == 'student' and hasattr(user_profile, 'student_record'):
            student = user_profile.student_record
            if student.current_section and student.current_section.grade:
                grade_announcements = queryset.filter(
                    target_audience='specific_grades',
                    target_grades=student.current_section.grade
                )
                filtered = filtered | grade_announcements

        filtered = filtered.distinct()
        serializer = self.get_serializer(filtered, many=True)
        return Response(serializer.data)


# ==============================================================================
# CIRCULAR VIEWSET
# ==============================================================================

class CircularViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'communications'
    """
    ViewSet for Circulars

    list: Get all circulars
    retrieve: Get a specific circular
    create: Create new circular (admin only, auto-generates circular_number)
    update/partial_update: Update circular (admin only)
    destroy: Delete circular (admin only)

    Custom actions:
    - publish: Publish a circular
    """
    queryset = Circular.all_objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['title', 'content', 'circular_number']
    ordering_fields = ['publish_date', 'created_at', 'circular_number']
    ordering = ['-circular_number']

    def get_serializer_class(self):
        """Use list serializer for list action"""
        if self.action == 'list':
            return CircularListSerializer
        return CircularSerializer

    def get_permissions(self):
        """
        Admin/staff only for create/update/delete
        Authenticated users for read
        """
        if self.action in ['create', 'update', 'partial_update', 'destroy', 'publish', 'unpublish']:
            self.permission_classes = [IsSchoolAdmin]
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()

    def get_queryset(self):
        """Filter circulars based on user role and query params"""
        queryset = super().get_queryset()

        # Admins see all
        if is_school_admin(self.request.user):
            is_published = self.request.query_params.get('is_published')
            if is_published is not None:
                queryset = queryset.filter(is_published=is_published.lower() == 'true')
        else:
            # Non-admins see only published circulars
            queryset = queryset.filter(is_published=True)

        # Filter by category
        category = self.request.query_params.get('category')
        if category:
            queryset = queryset.filter(category=category)

        # Filter by target audience
        target_audience = self.request.query_params.get('target_audience')
        if target_audience:
            queryset = queryset.filter(target_audience=target_audience)

        return queryset

    def perform_create(self, serializer):
        """Set created_by to current user (and the school)"""
        serializer.save(created_by=self.request.user, organization=require_organization(self.request))

    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        """Publish a circular"""
        circular = self.get_object()
        circular.is_published = True
        if not circular.publish_date:
            circular.publish_date = timezone.now()
        circular.save()
        from notifications.hub.publishers import publish_circular
        hub_result = publish_circular(circular)      # None = school not on the hub: legacy path below for everyone
        _push_published(circular, 'Circular', circular.title, (circular.description or circular.content)[:200],
                        skip_parents=hub_result is not None)
        serializer = self.get_serializer(circular)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def my_circulars(self, request):
        """Published circulars addressed to the current user's role."""
        profile = getattr(request.user, 'profile', None)
        if not profile:
            return Response([])
        queryset = self.get_queryset().filter(is_published=True).filter(
            Q(target_audience='all') |
            Q(target_audience=_AUDIENCE_FOR_ROLE.get(profile.role, profile.role))
        )
        return Response(CircularListSerializer(queryset, many=True, context={'request': request}).data)

    @action(detail=True, methods=['post'])
    def unpublish(self, request, pk=None):
        """Unpublish a circular"""
        circular = self.get_object()
        circular.is_published = False
        circular.save()
        return Response(self.get_serializer(circular).data)

    @action(detail=True, methods=['post'])
    def acknowledge(self, request, pk=None):
        """Record the current user's acknowledgment of a published circular (idempotent)."""
        circular = self.get_object()
        if not circular.is_published:
            return Response({'error': 'Circular is not published'},
                            status=status.HTTP_400_BAD_REQUEST)
        ack, created = CircularAcknowledgment.all_objects.get_or_create(
            circular=circular, user=request.user,
            defaults={'organization': circular.organization,
                      'comments': str(request.data.get('comments') or '')[:2000]},
        )
        return Response(CircularAcknowledgmentSerializer(ack).data,
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @action(detail=True, methods=['get'])
    def acknowledgments(self, request, pk=None):
        """List who has acknowledged this circular (admin/staff only)."""
        if not is_staff_or_admin(request.user):
            return Response({'detail': 'You do not have permission to perform this action.'},
                            status=status.HTTP_403_FORBIDDEN)
        circular = self.get_object()
        acks = circular.acknowledgments.select_related('user', 'circular')
        return Response(CircularAcknowledgmentSerializer(acks, many=True).data)


# ==============================================================================
# MESSAGE VIEWSET
# ==============================================================================

class MessageViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'communications'
    """
    ViewSet for Messages (Internal Messaging)

    list: Get all messages for current user
    retrieve: Get a specific message
    create: Send a new message

    Custom actions:
    - mark_read: Mark message(s) as read
    - inbox: Get received messages
    - sent: Get sent messages
    - conversation: Get conversation thread
    """
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['subject', 'content']
    ordering_fields = ['created_at', 'is_read']
    ordering = ['-created_at']
    permission_classes = [IsAuthenticated]
    queryset = Message.all_objects.all()

    def get_serializer_class(self):
        """Use appropriate serializer based on action"""
        if self.action == 'list':
            return MessageListSerializer
        elif self.action == 'conversation':
            return MessageThreadSerializer
        return MessageSerializer

    def get_queryset(self):
        """Get messages for current user (sent or received)"""
        user = self.request.user
        return super().get_queryset().filter(
            Q(sender=user) | Q(recipient=user)
        ).select_related('sender', 'recipient')

    def perform_create(self, serializer):
        """Set sender to current user"""
        message = serializer.save(sender=self.request.user, organization=require_organization(self.request))
        try:
            from notifications.push import notify_and_push
            if message.recipient_id:
                notify_and_push(
                    [message.recipient_id], message.organization,
                    f'New message from {self.request.user.get_full_name() or self.request.user.username}',
                    (message.subject or message.content or '')[:200],
                    event_type='message_received', related_model='communications.Message',
                    related_object_id=message.pk,
                )
        except Exception:
            pass

    @action(detail=True, methods=['post'])
    def mark_read(self, request, pk=None):
        """Mark a message as read"""
        message = self.get_object()

        # Only recipient can mark as read
        if message.recipient != request.user:
            return Response(
                {'error': 'You can only mark your own messages as read'},
                status=status.HTTP_403_FORBIDDEN
            )

        message.mark_as_read()
        serializer = self.get_serializer(message)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def inbox(self, request):
        """Get received messages for current user"""
        queryset = self.get_queryset().filter(
            recipient=request.user,
            parent_message__isnull=True  # Only top-level messages
        ).select_related('sender', 'recipient')

        # Filter by is_read
        is_read = request.query_params.get('is_read')
        if is_read is not None:
            queryset = queryset.filter(is_read=is_read.lower() == 'true')

        serializer = MessageListSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def sent(self, request):
        """Get sent messages for current user"""
        queryset = self.get_queryset().filter(
            sender=request.user,
            parent_message__isnull=True  # Only top-level messages
        ).select_related('sender', 'recipient')

        serializer = MessageListSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def conversation(self, request, pk=None):
        """Get conversation thread for a message"""
        message = self.get_object()

        # Get root message of the thread
        root_message = message
        while root_message.parent_message:
            root_message = root_message.parent_message

        serializer = MessageThreadSerializer(root_message)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def threads(self, request):
        """Conversation summaries: one entry per top-level message the user is part of."""
        user = request.user
        roots = self.get_queryset().filter(parent_message__isnull=True)
        out = []
        for root in roots:
            msgs = [root] + list(
                self.get_queryset().filter(parent_message=root).order_by('created_at')
            )
            last = msgs[-1]
            people = {}
            for m in msgs:
                for u in (m.sender, m.recipient):
                    people[u.id] = {'id': u.id, 'name': u.get_full_name() or u.username}
            out.append({
                'thread_id': str(root.id),
                'subject': root.subject,
                'participants': list(people.values()),
                'last_message': MessageListSerializer(last).data,
                'unread_count': sum(1 for m in msgs if m.recipient_id == user.id and not m.is_read),
                'message_count': len(msgs),
                'created_at': root.created_at,
                'updated_at': last.created_at,
            })
        out.sort(key=lambda t: t['updated_at'], reverse=True)
        return Response(out)


# ==============================================================================
# SEND HELPERS (single place that would call the external SMS/email provider)
# ==============================================================================

def _record_sms(organization, phone, message, template_used=''):
    sms_log = SMSLog.objects.create(
        organization=organization, recipient_phone=phone, message=message,
        template_used=template_used, status='pending',
    )
    # TODO: Integrate with actual SMS provider; for now just mark as sent
    sms_log.status = 'sent'
    sms_log.sent_at = timezone.now()
    sms_log.save()
    return sms_log


def _record_email(organization, address, subject, body, template_used=''):
    email_log = EmailLog.objects.create(
        organization=organization, recipient_email=address, subject=subject,
        body=body, template_used=template_used, status='pending',
    )
    # TODO: Integrate with actual email provider; for now just mark as sent
    email_log.status = 'sent'
    email_log.sent_at = timezone.now()
    email_log.save()
    return email_log


# ==============================================================================
# SMS LOG VIEWSET
# ==============================================================================

class SMSLogViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    required_feature = 'communications'
    """
    ViewSet for SMS Logs (Read-only with bulk send action)

    list: Get all SMS logs (admin only)
    retrieve: Get a specific SMS log (admin only)

    Custom actions:
    - send_bulk: Send bulk SMS (admin only)
    """
    queryset = SMSLog.all_objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['recipient_phone', 'message']
    ordering_fields = ['created_at', 'sent_at', 'status']
    ordering = ['-created_at']
    permission_classes = [IsSchoolAdmin]

    def get_serializer_class(self):
        """Use appropriate serializer based on action"""
        if self.action == 'list':
            return SMSLogListSerializer
        elif self.action == 'send':
            return SendSMSSerializer
        elif self.action == 'send_bulk':
            return BulkSMSSerializer
        return SMSLogSerializer

    def get_queryset(self):
        """Filter SMS logs based on query params"""
        queryset = super().get_queryset()

        # Filter by status
        status_param = self.request.query_params.get('status')
        if status_param:
            queryset = queryset.filter(status=status_param)

        # Filter by recipient phone
        recipient_phone = self.request.query_params.get('recipient_phone')
        if recipient_phone:
            queryset = queryset.filter(recipient_phone__icontains=recipient_phone)

        return queryset

    @action(detail=False, methods=['post'])
    def send(self, request):
        """
        Send one SMS (admin only).

        Payload: {"recipient_phone": "+1234567890", "message": "...", "template_used": ""}
        """
        serializer = SendSMSSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        sms_log = _record_sms(
            require_organization(request), data['recipient_phone'], data['message'],
            data.get('template_used', ''),
        )
        return Response(SMSLogSerializer(sms_log).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'])
    def send_bulk(self, request):
        """
        Send bulk SMS

        Expected payload:
        {
            "phone_numbers": ["+1234567890", "+0987654321"],
            "message": "Your message here",
            "template_used": "optional_template_id"
        }
        """
        serializer = BulkSMSSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        phone_numbers = serializer.validated_data['phone_numbers']
        message = serializer.validated_data['message']
        template_used = serializer.validated_data.get('template_used', '')

        # Create SMS log entries
        sms_logs = []
        organization = require_organization(request)
        for phone in phone_numbers:
            sms_logs.append(_record_sms(organization, phone, message, template_used))

        return Response({
            'message': f'SMS sent to {len(phone_numbers)} recipients',
            'sms_logs': SMSLogSerializer(sms_logs, many=True).data
        }, status=status.HTTP_201_CREATED)


# ==============================================================================
# EMAIL LOG VIEWSET
# ==============================================================================

class EmailLogViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    required_feature = 'communications'
    """
    ViewSet for Email Logs (Read-only with bulk send action)

    list: Get all email logs (admin only)
    retrieve: Get a specific email log (admin only)

    Custom actions:
    - send_bulk: Send bulk emails (admin only)
    """
    queryset = EmailLog.all_objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['recipient_email', 'subject', 'body']
    ordering_fields = ['created_at', 'sent_at', 'status']
    ordering = ['-created_at']
    permission_classes = [IsSchoolAdmin]

    def get_serializer_class(self):
        """Use appropriate serializer based on action"""
        if self.action == 'list':
            return EmailLogListSerializer
        elif self.action == 'send':
            return SendEmailSerializer
        elif self.action == 'send_bulk':
            return BulkEmailSerializer
        return EmailLogSerializer

    def get_queryset(self):
        """Filter email logs based on query params"""
        queryset = super().get_queryset()

        # Filter by status
        status_param = self.request.query_params.get('status')
        if status_param:
            queryset = queryset.filter(status=status_param)

        # Filter by recipient email
        recipient_email = self.request.query_params.get('recipient_email')
        if recipient_email:
            queryset = queryset.filter(recipient_email__icontains=recipient_email)

        return queryset

    @action(detail=False, methods=['post'])
    def send(self, request):
        """
        Send one email (admin only).

        Payload: {"recipient_email": "a@b.com", "subject": "...", "body": "..."}
        """
        serializer = SendEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        email_log = _record_email(
            require_organization(request), data['recipient_email'], data['subject'],
            data['body'], data.get('template_used', ''),
        )
        return Response(EmailLogSerializer(email_log).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'])
    def send_bulk(self, request):
        """
        Send bulk emails

        Expected payload:
        {
            "email_addresses": ["user1@example.com", "user2@example.com"],
            "subject": "Your subject here",
            "body": "Your email body here",
            "template_used": "optional_template_id"
        }
        """
        serializer = BulkEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email_addresses = serializer.validated_data['email_addresses']
        subject = serializer.validated_data['subject']
        body = serializer.validated_data['body']
        template_used = serializer.validated_data.get('template_used', '')

        # Create email log entries
        email_logs = []
        organization = require_organization(request)
        for email in email_addresses:
            email_logs.append(_record_email(organization, email, subject, body, template_used))

        return Response({
            'message': f'Email sent to {len(email_addresses)} recipients',
            'email_logs': EmailLogSerializer(email_logs, many=True).data
        }, status=status.HTTP_201_CREATED)


# ==============================================================================
# STATS
# ==============================================================================

class CommunicationsStatsView(APIView):
    """GET /communications/stats/ - school-wide communication counts (admin/staff only)."""
    required_feature = 'communications'
    permission_classes = [IsStaffOrAdmin, HasFeature]

    def get(self, request):
        org = require_organization(request)

        def by(qs, field):
            return {r[field]: r['n'] for r in qs.values(field).annotate(n=Count('id'))}

        anns = Announcement.all_objects.filter(organization=org)
        circs = Circular.all_objects.filter(organization=org)
        msgs = Message.all_objects.filter(organization=org).filter(
            Q(sender=request.user) | Q(recipient=request.user))
        sms = SMSLog.all_objects.filter(organization=org)
        emails = EmailLog.all_objects.filter(organization=org)
        sent_states = ['sent', 'delivered']
        return Response({
            'announcements': {
                'total': anns.count(),
                'published': anns.filter(is_published=True).count(),
                'by_type': by(anns, 'announcement_type'),
                'by_priority': by(anns, 'priority'),
            },
            'circulars': {
                'total': circs.count(),
                'published': circs.filter(is_published=True).count(),
                'acknowledgments': CircularAcknowledgment.all_objects.filter(
                    organization=org).count(),
                'by_category': by(circs, 'category'),
            },
            'messages': {
                'total': msgs.count(),
                'unread': msgs.filter(recipient=request.user, is_read=False).count(),
                'sent': msgs.filter(sender=request.user).count(),
                'received': msgs.filter(recipient=request.user).count(),
            },
            'sms': {
                'total': sms.count(),
                'sent': sms.filter(status__in=sent_states).count(),
                'delivered': sms.filter(status='delivered').count(),
                'failed': sms.filter(status='failed').count(),
            },
            'email': {
                'total': emails.count(),
                'sent': emails.filter(status__in=sent_states).count(),
                'delivered': emails.filter(status='delivered').count(),
                'failed': emails.filter(status='failed').count(),
                'bounced': emails.filter(status='bounced').count(),
            },
        })


# ==============================================================================
# PTM EVENT VIEWSET
# ==============================================================================

class PTMEventViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'communications'
    """
    ViewSet for PTM Events

    list: Get all PTM events
    retrieve: Get a specific PTM event
    create: Create new PTM event (admin only)
    update/partial_update: Update PTM event (admin only)
    destroy: Delete PTM event (admin only)

    Custom actions:
    - activate: Activate a PTM event
    - deactivate: Deactivate a PTM event
    - event_bookings: Get all bookings for an event
    """
    queryset = PTMEvent.all_objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'description']
    ordering_fields = ['date', 'created_at']
    ordering = ['-date']

    def get_serializer_class(self):
        """Use list serializer for list action"""
        if self.action == 'list':
            return PTMEventListSerializer
        return PTMEventSerializer

    def get_permissions(self):
        """
        Admin/staff only for create/update/delete
        Authenticated users for read
        """
        if self.action in ['create', 'update', 'partial_update', 'destroy', 'activate', 'deactivate']:
            self.permission_classes = [IsSchoolAdmin]
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()

    def get_queryset(self):
        """Filter PTM events based on query params"""
        queryset = super().get_queryset()

        # Filter by is_active
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        # Filter by is_virtual
        is_virtual = self.request.query_params.get('is_virtual')
        if is_virtual is not None:
            queryset = queryset.filter(is_virtual=is_virtual.lower() == 'true')

        # Filter by date range
        start_date = self.request.query_params.get('start_date')
        end_date = self.request.query_params.get('end_date')
        if start_date:
            queryset = queryset.filter(date__gte=start_date)
        if end_date:
            queryset = queryset.filter(date__lte=end_date)

        return queryset

    def perform_create(self, serializer):
        """Set created_by to current user (and the school)"""
        serializer.save(created_by=self.request.user, organization=require_organization(self.request))

    @action(detail=True, methods=['post'])
    def activate(self, request, pk=None):
        """Activate a PTM event"""
        event = self.get_object()
        event.is_active = True
        event.save()
        serializer = self.get_serializer(event)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def deactivate(self, request, pk=None):
        """Deactivate a PTM event"""
        event = self.get_object()
        event.is_active = False
        event.save()
        serializer = self.get_serializer(event)
        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def event_bookings(self, request, pk=None):
        """Get all bookings for this event"""
        event = self.get_object()
        bookings = PTMBooking.objects.filter(
            slot__event=event
        ).select_related('slot', 'parent', 'student', 'slot__teacher')

        # Filter by status
        booking_status = request.query_params.get('status')
        if booking_status:
            bookings = bookings.filter(status=booking_status)

        serializer = PTMBookingListSerializer(bookings, many=True)
        return Response(serializer.data)


# ==============================================================================
# PTM SLOT VIEWSET
# ==============================================================================

class PTMSlotViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'communications'
    """
    ViewSet for PTM Slots

    list: Get all PTM slots
    retrieve: Get a specific PTM slot
    create: Create new PTM slot
    update/partial_update: Update PTM slot
    destroy: Delete PTM slot

    Custom actions:
    - bulk_create: Create multiple slots for a teacher
    - my_slots: Get slots for current teacher
    - available_slots: Get available slots for booking
    """
    tenant_lookup = 'event__organization'
    queryset = PTMSlot.objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['teacher__first_name', 'teacher__last_name', 'teacher__username']
    ordering_fields = ['start_time', 'created_at']
    ordering = ['event__date', 'start_time']
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ('create', 'update', 'partial_update', 'destroy', 'bulk_create'):
            self.permission_classes = [IsStaffOrAdmin]
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()

    def _check_owner(self, slot):
        """Teachers may only change their own slots; admins any slot in their school."""
        if not is_school_admin(self.request.user) and slot.teacher_id != self.request.user.id:
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied('You can only change your own slots.')

    def perform_update(self, serializer):
        self._check_owner(serializer.instance)
        serializer.save()

    def perform_destroy(self, instance):
        self._check_owner(instance)
        instance.delete()

    def get_serializer_class(self):
        """Use list serializer for list action"""
        if self.action == 'list':
            return PTMSlotListSerializer
        elif self.action == 'bulk_create':
            return BulkSlotCreateSerializer
        return PTMSlotSerializer

    def get_queryset(self):
        """Filter PTM slots based on query params and user role"""
        queryset = super().get_queryset().select_related('event', 'teacher')

        # Filter by event
        event = self.request.query_params.get('event')
        if event:
            queryset = queryset.filter(event__id=event)

        # Filter by teacher
        teacher = self.request.query_params.get('teacher')
        if teacher:
            queryset = queryset.filter(teacher__id=teacher)

        # Filter by is_available
        is_available = self.request.query_params.get('is_available')
        if is_available is not None:
            queryset = queryset.filter(is_available=is_available.lower() == 'true')

        return queryset

    @action(detail=False, methods=['post'])
    def bulk_create(self, request):
        """
        Bulk create slots for a teacher

        Expected payload:
        {
            "event": "event-uuid",
            "teacher": 123,
            "start_time": "09:00:00",
            "end_time": "12:00:00",
            "slot_duration": 15,  // optional, defaults to event's slot_duration
            "meeting_link": "https://meet.google.com/xyz"  // optional
        }
        """
        serializer = BulkSlotCreateSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)

        event_id = serializer.validated_data['event']
        teacher_id = serializer.validated_data['teacher']
        start_time = serializer.validated_data['start_time']
        end_time = serializer.validated_data['end_time']
        meeting_link = serializer.validated_data.get('meeting_link', '')

        # Get event and teacher (both must belong to the caller's school)
        organization = require_organization(request)
        event = PTMEvent.objects.filter(id=event_id, organization=organization).first()
        teacher = User.objects.filter(id=teacher_id, profile__organization=organization).first()
        if event is None or teacher is None:
            return Response(
                {'error': 'Event or teacher not found.'},
                status=status.HTTP_404_NOT_FOUND
            )
        if not is_school_admin(request.user) and teacher.id != request.user.id:
            return Response(
                {'error': 'You can only create slots for yourself.'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Get slot duration
        slot_duration = serializer.validated_data.get('slot_duration', event.slot_duration_minutes)
        if not slot_duration or slot_duration < 1:
            return Response(
                {'slot_duration': ['Slot duration must be at least 1 minute.']},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Generate slots
        slots = []
        current_time = datetime.combine(datetime.today(), start_time)
        end_datetime = datetime.combine(datetime.today(), end_time)

        while current_time < end_datetime:
            slot_end = current_time + timedelta(minutes=slot_duration)
            if slot_end > end_datetime:
                break

            # Check if slot already exists
            existing_slot = PTMSlot.objects.filter(
                event=event,
                teacher=teacher,
                start_time=current_time.time()
            ).first()

            if not existing_slot:
                slot = PTMSlot.objects.create(
                    event=event,
                    teacher=teacher,
                    start_time=current_time.time(),
                    end_time=slot_end.time(),
                    meeting_link=meeting_link
                )
                slots.append(slot)

            current_time = slot_end

        return Response({
            'message': f'Created {len(slots)} slots',
            'slots': PTMSlotSerializer(slots, many=True).data
        }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'])
    def my_slots(self, request):
        """Get slots for current teacher"""
        queryset = self.get_queryset().filter(teacher=request.user)
        serializer = PTMSlotSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def available_slots(self, request):
        """Get available slots for booking"""
        queryset = self.get_queryset().filter(
            is_available=True,
            event__is_active=True
        )

        # Only show slots for future or today's events
        today = timezone.now().date()
        queryset = queryset.filter(event__date__gte=today)

        serializer = PTMSlotListSerializer(queryset, many=True)
        return Response(serializer.data)


# ==============================================================================
# PTM BOOKING VIEWSET
# ==============================================================================

class PTMBookingViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'communications'
    """
    ViewSet for PTM Bookings

    list: Get all PTM bookings
    retrieve: Get a specific PTM booking
    create: Create new PTM booking (book a slot)
    update/partial_update: Update PTM booking
    destroy: Delete PTM booking (cancel booking)

    Custom actions:
    - my_bookings: Get bookings for current parent
    - cancel: Cancel a booking
    - mark_completed: Mark booking as completed
    - mark_no_show: Mark booking as no show
    - mark_attendance: Mark parent attendance
    """
    tenant_lookup = 'slot__event__organization'
    queryset = PTMBooking.objects.all()
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['student__first_name', 'student__last_name', 'parent__username']
    ordering_fields = ['created_at', 'slot__event__date', 'slot__start_time']
    ordering = ['-slot__event__date', 'slot__start_time']
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        """Use list serializer for list action"""
        if self.action == 'list':
            return PTMBookingListSerializer
        return PTMBookingSerializer

    def get_queryset(self):
        """Filter PTM bookings based on query params and user role"""
        queryset = super().get_queryset().select_related(
            'slot', 'slot__event', 'slot__teacher', 'parent', 'student'
        )

        # Non-admin users see only their own bookings or bookings for their students
        if not is_school_admin(self.request.user):
            # Parents see their bookings
            # Teachers see bookings for their slots
            queryset = queryset.filter(
                Q(parent=self.request.user) |
                Q(slot__teacher=self.request.user)
            )

        # Filter by status
        booking_status = self.request.query_params.get('status')
        if booking_status:
            queryset = queryset.filter(status=booking_status)

        # Filter by event
        event = self.request.query_params.get('event')
        if event:
            queryset = queryset.filter(slot__event__id=event)

        # Filter by student
        student = self.request.query_params.get('student')
        if student:
            queryset = queryset.filter(student__id=student)

        # Filter by teacher
        teacher = self.request.query_params.get('teacher')
        if teacher:
            queryset = queryset.filter(slot__teacher__id=teacher)

        return queryset

    def perform_create(self, serializer):
        """Set parent to current user"""
        require_organization(self.request)
        try:
            serializer.save(parent=self.request.user)
        except DjangoValidationError as exc:
            raise DRFValidationError({'detail': exc.messages})

    def perform_update(self, serializer):
        booking = serializer.instance
        user = self.request.user
        if not (is_school_admin(user) or booking.parent_id == user.id or booking.slot.teacher_id == user.id):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied('You cannot change this booking.')
        serializer.save()

    def perform_destroy(self, instance):
        user = self.request.user
        if not (is_school_admin(user) or instance.parent_id == user.id):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied('You can only delete your own bookings.')
        slot = instance.slot
        was_active = instance.status == 'booked'
        instance.delete()
        if was_active and not PTMBooking.objects.filter(slot=slot, status='booked').exists():
            slot.is_available = True
            slot.save(update_fields=['is_available', 'updated_at'])

    @action(detail=False, methods=['get'])
    def my_bookings(self, request):
        """Get bookings for current user (parent or teacher)"""
        queryset = self.get_queryset().filter(
            Q(parent=request.user) | Q(slot__teacher=request.user)
        )
        serializer = PTMBookingSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Cancel a booking"""
        booking = self.get_object()

        # Only parent or admin can cancel
        if booking.parent != request.user and not is_school_admin(request.user):
            return Response(
                {'error': 'You can only cancel your own bookings'},
                status=status.HTTP_403_FORBIDDEN
            )

        if booking.status != 'booked':
            return Response(
                {'error': 'Only active bookings can be cancelled'},
                status=status.HTTP_400_BAD_REQUEST
            )

        booking.status = 'cancelled'
        booking.save()
        serializer = self.get_serializer(booking)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def mark_completed(self, request, pk=None):
        """Mark booking as completed"""
        booking = self.get_object()

        # Only teacher or admin can mark completed
        if booking.slot.teacher != request.user and not is_school_admin(request.user):
            return Response(
                {'error': 'Only the teacher can mark bookings as completed'},
                status=status.HTTP_403_FORBIDDEN
            )

        booking.status = 'completed'
        booking.save()
        serializer = self.get_serializer(booking)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def mark_no_show(self, request, pk=None):
        """Mark booking as no show"""
        booking = self.get_object()

        # Only teacher or admin can mark no show
        if booking.slot.teacher != request.user and not is_school_admin(request.user):
            return Response(
                {'error': 'Only the teacher can mark bookings as no show'},
                status=status.HTTP_403_FORBIDDEN
            )

        booking.status = 'no_show'
        booking.save()
        serializer = self.get_serializer(booking)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def mark_attendance(self, request, pk=None):
        """Mark parent attendance"""
        booking = self.get_object()

        # Only teacher or admin can mark attendance
        if booking.slot.teacher != request.user and not is_school_admin(request.user):
            return Response(
                {'error': 'Only the teacher can mark attendance'},
                status=status.HTTP_403_FORBIDDEN
            )

        attended = request.data.get('attended', True)
        if isinstance(attended, str):
            attended = attended.strip().lower() in ('true', '1', 'yes')
        booking.parent_attended = bool(attended)
        booking.attendance_marked_at = timezone.now()
        booking.attendance_marked_by = request.user
        booking.save()

        serializer = self.get_serializer(booking)
        return Response(serializer.data)
