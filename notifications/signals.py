"""
Notification Signals

Django signals for triggering automatic push notifications based on events.

Requirements (FR53-FR58):
- FR53: Send push notifications for critical events
- FR54: Notify parents when child is marked absent
- FR55: Send fee payment reminders
- FR57: Notify parents of new circulars and notices
"""

import logging
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.conf import settings

from .models import DeviceToken
from .fcm_service import (
    FCMService,
    send_absence_notification,
    send_circular_notification,
    send_grade_published_notification,
)

logger = logging.getLogger(__name__)


# ==============================================================================
# ATTENDANCE SIGNALS (FR54)
# ==============================================================================

def absence_notices_enabled(organization_id):
    """AttendanceSettings.notify_parents_on_absent for this school.

    A school with no settings row yet has never been asked, so it keeps the
    original behaviour (notify). Once the row exists (created with the
    settings screen, default False) the school's choice wins.
    """
    from academics.models import AttendanceSettings
    row = (AttendanceSettings.all_objects.filter(organization_id=organization_id)
           .values_list('notify_parents_on_absent', flat=True).first())
    return True if row is None else bool(row)


@receiver(post_save, sender='academics.Attendance')
def notify_parent_of_absence(sender, instance, created, **kwargs):
    """
    FR54: Notify parents when child is marked absent

    Triggered when an attendance record is created with status 'absent'
    """
    if not created:
        return

    if instance.status != 'absent':
        return

    # Period-by-period schools: one absence notice per student per day (the first absent period)
    if instance.period_id and type(instance).objects.filter(
            student_id=instance.student_id, date=instance.date, period__isnull=False, status='absent',
    ).exclude(pk=instance.pk).exists():
        return

    if not absence_notices_enabled(instance.student.organization_id):
        logger.debug("notify_parents_on_absent is off for this school, skipping absence notification")
        return

    # Schools on the notification hub: the hub owns in-app, push, WhatsApp, SMS and calls.
    from .hub import hub_enabled
    if hub_enabled(instance.student.organization):
        _publish_absence_to_hub(instance)
        return

    # In-app notice first: visible in the parent's notification list even when push is not configured.
    _create_absence_inapp_notices(instance)

    if not FCMService.is_available():
        logger.debug("FCM not available, skipping absence push")
        return

    try:
        student = instance.student
        attendance_date = instance.date.strftime('%B %d, %Y')

        # Get parent device tokens
        parent_tokens = get_parent_device_tokens(student)

        if parent_tokens:
            result = send_absence_notification(
                student_name=student.full_name,
                parent_tokens=parent_tokens,
                date=attendance_date
            )
            logger.info(
                f"Sent absence notification for {student.full_name}: "
                f"{result.get('success_count', 0)} succeeded"
            )

    except Exception as e:
        logger.error(f"Failed to send absence notification: {e}")


def _publish_absence_to_hub(attendance):
    """child_absent_no_leave (severity 5) unless a leave is on record (severity 2, never a call)."""
    try:
        from .hub import publish
        from .hub.leave import has_approved_leave
        student = attendance.student
        on_leave = has_approved_leave(student, attendance.date)
        publish(
            'child_absent_with_leave_info' if on_leave else 'child_absent_no_leave', student=student,
            organization=student.organization, source='attendance',
            payload={'date': attendance.date.isoformat(), 'inapp': {
                'title': 'Absence recorded',
                'body': f'{student.full_name} was marked absent on {attendance.date.strftime("%B %d, %Y")}.',
                'event_type': 'attendance_absent', 'related_model': 'academics.Attendance',
                'related_object_id': str(attendance.id), 'priority': 'high',
                'metadata': {'student_id': str(student.id), 'date': attendance.date.isoformat()}}})
    except Exception:  # a notification problem must never break marking attendance
        logger.exception('Failed to publish absence to the notification hub')


def _create_absence_inapp_notices(attendance):
    """One in-app Notification row per parent user with portal access (honours their preferences)."""
    try:
        from django.contrib.auth import get_user_model
        from academics.models import Student
        from .models import Notification
        from .targets import parent_user_ids_of_students

        student = attendance.student
        user_ids = parent_user_ids_of_students(Student.objects.filter(pk=student.pk))
        if not user_ids:
            return
        date_text = attendance.date.strftime('%B %d, %Y')
        rows = []
        for user in get_user_model().objects.filter(pk__in=user_ids):
            prefs = getattr(user, 'notification_preferences', None)
            if prefs is not None and not prefs.is_channel_enabled('in_app', 'attendance_absent'):
                continue
            rows.append(Notification(
                user=user, title='Absence recorded',
                body=f'{student.full_name} was marked absent on {date_text}.',
                channel='in_app', event_type='attendance_absent', related_model='academics.Attendance',
                related_object_id=attendance.id, status='sent', priority='high',
                metadata={'student_id': str(student.id), 'date': attendance.date.isoformat()},
            ))
        Notification.objects.bulk_create(rows)
    except Exception as e:  # a notification problem must never break marking attendance
        logger.error(f"Failed to create in-app absence notification: {e}")


# ==============================================================================
# GRADE PUBLICATION SIGNALS
# ==============================================================================

@receiver(post_save, sender='academics.StudentMark')
def notify_grade_published(sender, instance, created, **kwargs):
    """
    Notify parents when exam grades are published

    Triggered when a student mark is created
    """
    if not created:
        # Only notify on creation, not updates
        return

    if not FCMService.is_available():
        logger.debug("FCM not available, skipping grade notification")
        return

    try:
        # Get student from enrollment
        student = instance.enrollment.student if hasattr(instance, 'enrollment') else None
        if not student:
            return

        exam_name = instance.exam.name if hasattr(instance, 'exam') else "Exam"

        # Get parent device tokens
        parent_tokens = get_parent_device_tokens(student)

        if parent_tokens:
            result = send_grade_published_notification(
                student_name=f"{student.first_name} {student.last_name}",
                exam_name=exam_name,
                parent_tokens=parent_tokens
            )
            logger.info(
                f"Sent grade notification for {student.first_name}: "
                f"{result.get('success_count', 0)} succeeded"
            )

    except Exception as e:
        logger.error(f"Failed to send grade notification: {e}")


# ==============================================================================
# HELPER FUNCTIONS
# ==============================================================================

def _tokens_for_users(user_ids):
    return list(
        DeviceToken.objects.filter(
            user_id__in=user_ids,
            is_active=True
        ).values_list('token', flat=True)
    )


def get_parent_device_tokens(student):
    """
    Get active FCM device tokens for all parents linked to a student
    """
    try:
        from .targets import parent_user_ids_of_students
        from academics.models import Student
        return _tokens_for_users(
            parent_user_ids_of_students(Student.objects.filter(pk=student.pk))
        )
    except Exception as e:
        logger.error(f"Error getting parent device tokens: {e}")
        return []


def get_all_parent_device_tokens(organization):
    """
    Get active FCM device tokens for all parent users of ONE school
    """
    try:
        from .targets import parent_user_ids
        return _tokens_for_users(parent_user_ids(organization))
    except Exception as e:
        logger.error(f"Error getting all parent device tokens: {e}")
        return []


def get_class_parent_device_tokens(class_id, organization=None):
    """
    Get active FCM device tokens for parents of students in a section.
    """
    try:
        from academics.models import Student
        from .targets import parent_user_ids_of_students

        students = Student.objects.filter(current_section_id=class_id)
        if organization is not None:
            students = students.filter(organization=organization)
        return _tokens_for_users(parent_user_ids_of_students(students))
    except Exception as e:
        logger.error(f"Error getting class parent device tokens: {e}")
        return []
