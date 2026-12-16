"""
Transport Signals - Bus Tracking Notifications

Handles automatic push notifications for bus tracking events (FR104):
- Bus arrival at stops
- Bus departure from stops
- Delay notifications
"""

import logging
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

logger = logging.getLogger(__name__)


# ==============================================================================
# BUS ARRIVAL NOTIFICATIONS (FR104)
# ==============================================================================

@receiver(post_save, sender='transport.TripStopLog')
def notify_bus_arrival_at_stop(sender, instance, created, **kwargs):
    """
    FR104: Trigger notification when bus arrives at a stop

    Triggered when TripStopLog is created (bus marks arrival at stop).
    Sends push notifications to parents of students assigned to that stop.
    """
    from notifications.fcm_service import (
        FCMService,
        send_bus_arrival_notification,
        send_bus_departure_notification
    )
    from notifications.models import BusNotificationPreference, DeviceToken
    from transport.models import StudentStopAssignment
    from academics.models import AcademicYear

    # Only process on creation (arrival) or when departure is set
    if not created and not instance.departure_time:
        return

    # Schools on the notification hub get arrival alerts through it (departure stays as before).
    if created and instance.arrival_time:
        try:
            if _publish_arrival_to_hub(instance):
                return
        except Exception as e:
            logger.error(f"Failed to publish bus arrival to the hub: {e}", exc_info=True)
            return

    if not FCMService.is_available():
        logger.debug("FCM not available, skipping bus arrival notification")
        return

    try:
        trip = instance.trip
        route_stop = instance.route_stop
        bus_stop = route_stop.bus_stop
        vehicle = trip.vehicle

        if not vehicle:
            logger.warning(f"No vehicle assigned to trip {trip.id}")
            return

        vehicle_number = vehicle.vehicle_number
        stop_name = bus_stop.name

        # Get current academic year
        # (of the trip's own school: signals also run outside a request, where
        # the default manager is not school-filtered)
        current_year = AcademicYear.all_objects.filter(
            organization_id=trip.route.organization_id, is_current=True
        ).first()
        if not current_year:
            logger.warning("No current academic year found")
            return

        # Find all students assigned to this stop
        assignments = StudentStopAssignment.objects.filter(
            is_active=True,
            academic_year=current_year
        ).select_related('student')

        # Filter based on trip type (pickup or drop)
        if trip.trip_type == 'pickup':
            assignments = assignments.filter(pickup_stop=bus_stop, pickup_route=trip.route)
        else:
            assignments = assignments.filter(drop_stop=bus_stop, drop_route=trip.route)

        if not assignments.exists():
            logger.info(f"No students assigned to stop {stop_name} for {trip.trip_type} trip")
            return

        # Process notifications for each student's parents
        notifications_sent = 0
        for assignment in assignments:
            student = assignment.student

            # Get parent tokens for this student
            parent_tokens = get_parent_device_tokens_for_student(
                student,
                notify_type='arrival' if created else 'departure'
            )

            if not parent_tokens:
                continue

            # Send appropriate notification
            if created and instance.arrival_time:
                # Bus arrived
                result = send_bus_arrival_notification(
                    stop_name=stop_name,
                    vehicle_number=vehicle_number,
                    parent_tokens=parent_tokens,
                    student_name=student.full_name,
                    trip_id=str(trip.id)
                )
                notifications_sent += result.get('success_count', 0)

            elif instance.departure_time and not created:
                # Bus departed
                result = send_bus_departure_notification(
                    stop_name=stop_name,
                    vehicle_number=vehicle_number,
                    parent_tokens=parent_tokens,
                    student_name=student.full_name,
                    trip_id=str(trip.id)
                )
                notifications_sent += result.get('success_count', 0)

        logger.info(
            f"Sent {notifications_sent} bus {'arrival' if created else 'departure'} "
            f"notifications for stop {stop_name}"
        )

    except Exception as e:
        logger.error(f"Failed to send bus arrival notification: {e}", exc_info=True)


def _publish_arrival_to_hub(log):
    """bus_arriving per student at the stop. True when the hub handled it (school is on the hub)."""
    from academics.models import AcademicYear
    from notifications.hub import hub_enabled, publish
    from transport.models import StudentStopAssignment
    trip = log.trip
    org = trip.route.organization
    if not hub_enabled(org):
        return False
    bus_stop = log.route_stop.bus_stop
    year = AcademicYear.all_objects.filter(organization_id=org.id, is_current=True).first()
    if year is None or trip.vehicle is None:
        return True
    assignments = StudentStopAssignment.objects.filter(is_active=True, academic_year=year).select_related('student')
    if trip.trip_type == 'pickup':
        assignments = assignments.filter(pickup_stop=bus_stop, pickup_route=trip.route)
    else:
        assignments = assignments.filter(drop_stop=bus_stop, drop_route=trip.route)
    for a in assignments:
        if a.student.organization_id != org.id:
            continue
        publish('bus_arriving', student=a.student, organization=org, source='transport',
                subject_key=f'{trip.id}:{bus_stop.id}',
                payload={'stop': bus_stop.name, 'vehicle': trip.vehicle.vehicle_number, 'trip_id': str(trip.id)})
    return True


# ==============================================================================
# HELPER FUNCTIONS
# ==============================================================================

def get_parent_device_tokens_for_student(student, notify_type='arrival'):
    """
    Get FCM device tokens for parents of a specific student,
    respecting their bus notification preferences.

    Args:
        student: Student instance
        notify_type: 'arrival' or 'departure'

    Returns:
        List of FCM device tokens
    """
    from accounts.models import UserProfile
    from notifications.models import DeviceToken, BusNotificationPreference

    tokens = []

    try:
        # Get parent user profiles linked to this student
        from academics.models import StudentParent
        from academics.models_safety import relationship_active_q
        linked_parents = StudentParent.objects.filter(
            relationship_active_q(), student=student, portal_access=True,
            parent__deleted_at__isnull=True,
        ).values('parent_id')
        parent_profiles = UserProfile.objects.filter(
            role='parent',
            parent_record__in=linked_parents
        ).select_related('user').distinct()

        for profile in parent_profiles:
            user = profile.user

            # Check if user has bus notification preferences
            try:
                prefs = BusNotificationPreference.objects.get(
                    user=user,
                    student=student
                )
            except BusNotificationPreference.DoesNotExist:
                # Try to get general preference (no specific student)
                try:
                    prefs = BusNotificationPreference.objects.get(
                        user=user,
                        student__isnull=True
                    )
                except BusNotificationPreference.DoesNotExist:
                    # Default: allow notifications
                    prefs = None

            # Check if this notification type is enabled
            if prefs:
                if notify_type == 'arrival' and not prefs.notify_on_arrival:
                    continue
                if notify_type == 'departure' and not prefs.notify_on_departure:
                    continue
                if not prefs.notify_via_push:
                    continue

            # Get active device tokens for this user
            user_tokens = DeviceToken.objects.filter(
                user=user,
                is_active=True
            ).values_list('token', flat=True)

            tokens.extend(user_tokens)

    except Exception as e:
        logger.error(f"Error getting parent device tokens: {e}")

    return list(set(tokens))  # Remove duplicates


def get_students_at_stop(bus_stop, route, trip_type, academic_year):
    """
    Get all students assigned to a specific stop for a route.

    Args:
        bus_stop: BusStop instance
        route: Route instance
        trip_type: 'pickup' or 'drop'
        academic_year: AcademicYear instance

    Returns:
        QuerySet of StudentStopAssignment
    """
    from transport.models import StudentStopAssignment

    assignments = StudentStopAssignment.objects.filter(
        is_active=True,
        academic_year=academic_year
    ).select_related('student')

    if trip_type == 'pickup':
        assignments = assignments.filter(pickup_stop=bus_stop, pickup_route=route)
    else:
        assignments = assignments.filter(drop_stop=bus_stop, drop_route=route)

    return assignments
