"""
Firebase Cloud Messaging (FCM) Service

Handles sending push notifications via Firebase Cloud Messaging.
Supports sending to individual devices, topics, and bulk sends.

Requirements (FR53-FR58):
- FR53: Send push notifications for critical events
- FR54: Notify parents when child is marked absent
- FR55: Send fee payment reminders
- FR56: Admin can send announcements to all parents or specific classes
- FR57: Notify parents of new circulars and notices
- FR58: Log all notifications with delivery status
"""

import logging
from typing import List, Dict, Optional
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

# Firebase Admin SDK initialization
FCM_AVAILABLE = False
firebase_admin = None
messaging = None

try:
    import firebase_admin
    from firebase_admin import credentials, messaging

    # Check if Firebase is already initialized
    if not firebase_admin._apps:
        # Initialize Firebase Admin SDK
        firebase_config_path = getattr(settings, 'FIREBASE_SERVICE_ACCOUNT_KEY_PATH', None)

        if firebase_config_path:
            try:
                cred = credentials.Certificate(firebase_config_path)
                firebase_admin.initialize_app(cred)
                logger.info("Firebase Admin SDK initialized successfully")
                FCM_AVAILABLE = True
            except Exception as e:
                logger.warning(f"Failed to initialize Firebase Admin SDK: {e}")
                FCM_AVAILABLE = False
        else:
            logger.info("FIREBASE_SERVICE_ACCOUNT_KEY_PATH not configured - FCM disabled")
            FCM_AVAILABLE = False
    else:
        FCM_AVAILABLE = True

except ImportError:
    logger.info("firebase-admin package not installed. FCM notifications disabled.")
    FCM_AVAILABLE = False


class FCMService:
    """
    Service class for sending push notifications via Firebase Cloud Messaging
    """

    @staticmethod
    def is_available() -> bool:
        """Check if FCM service is available"""
        return FCM_AVAILABLE

    @staticmethod
    def send_to_device(
        device_token: str,
        title: str,
        body: str,
        data: Optional[Dict] = None,
        priority: str = "high",
        notification_id: Optional[str] = None
    ) -> Dict:
        """
        Send push notification to a single device

        Args:
            device_token: FCM device token
            title: Notification title
            body: Notification body
            data: Additional data payload
            priority: Notification priority ("high" or "normal")
            notification_id: Optional notification ID for tracking

        Returns:
            Dict with success status and message_id or error
        """
        if not FCMService.is_available():
            logger.debug("FCM not available, skipping notification")
            return {
                'success': False,
                'error': 'FCM service not available',
                'message_id': None
            }

        try:
            # Build the notification payload
            notification = messaging.Notification(
                title=title,
                body=body
            )

            # Build data payload
            data_payload = data or {}
            if notification_id:
                data_payload['notification_id'] = str(notification_id)

            # Add timestamp
            data_payload['timestamp'] = timezone.now().isoformat()

            # Convert all data values to strings (FCM requirement)
            data_payload = {k: str(v) for k, v in data_payload.items()}

            # Android-specific config
            android_config = messaging.AndroidConfig(
                priority=priority,
                notification=messaging.AndroidNotification(
                    sound='default',
                    click_action='FLUTTER_NOTIFICATION_CLICK'
                )
            )

            # iOS-specific config
            apns_config = messaging.APNSConfig(
                payload=messaging.APNSPayload(
                    aps=messaging.Aps(
                        sound='default',
                        badge=1
                    )
                )
            )

            # Build message
            message = messaging.Message(
                notification=notification,
                data=data_payload,
                token=device_token,
                android=android_config,
                apns=apns_config
            )

            # Send message
            response = messaging.send(message)

            logger.info(f"FCM notification sent successfully: {response}")

            return {
                'success': True,
                'message_id': response,
                'error': None
            }

        except messaging.UnregisteredError:
            logger.warning(f"Device token is invalid or unregistered: {device_token[:20]}...")
            return {
                'success': False,
                'error': 'Device token invalid or unregistered',
                'message_id': None,
                'should_remove_token': True
            }

        except Exception as e:
            logger.error(f"Failed to send FCM notification: {e}")
            return {
                'success': False,
                'error': str(e),
                'message_id': None
            }

    @staticmethod
    def send_to_multiple_devices(
        device_tokens: List[str],
        title: str,
        body: str,
        data: Optional[Dict] = None,
        priority: str = "high"
    ) -> Dict:
        """
        Send push notification to multiple devices (up to 500)

        Args:
            device_tokens: List of FCM device tokens
            title: Notification title
            body: Notification body
            data: Additional data payload
            priority: Notification priority

        Returns:
            Dict with success_count, failure_count, and responses
        """
        if not FCMService.is_available():
            return {
                'success_count': 0,
                'failure_count': len(device_tokens),
                'error': 'FCM service not available'
            }

        if not device_tokens:
            return {
                'success_count': 0,
                'failure_count': 0,
                'error': 'No device tokens provided'
            }

        try:
            # Build the notification payload
            notification = messaging.Notification(
                title=title,
                body=body
            )

            # Build data payload
            data_payload = data or {}
            data_payload['timestamp'] = timezone.now().isoformat()
            data_payload = {k: str(v) for k, v in data_payload.items()}

            # Android-specific config
            android_config = messaging.AndroidConfig(
                priority=priority,
                notification=messaging.AndroidNotification(
                    sound='default',
                    click_action='FLUTTER_NOTIFICATION_CLICK'
                )
            )

            # iOS-specific config
            apns_config = messaging.APNSConfig(
                payload=messaging.APNSPayload(
                    aps=messaging.Aps(
                        sound='default',
                        badge=1
                    )
                )
            )

            # Build multicast message (FCM limit is 500 tokens per request)
            message = messaging.MulticastMessage(
                notification=notification,
                data=data_payload,
                tokens=device_tokens[:500],
                android=android_config,
                apns=apns_config
            )

            # Send message
            response = messaging.send_each_for_multicast(message)

            logger.info(
                f"FCM multicast notification sent: {response.success_count} succeeded, "
                f"{response.failure_count} failed"
            )

            # Build response with details
            responses = []
            failed_tokens = []
            for idx, resp in enumerate(response.responses):
                if resp.success:
                    responses.append({
                        'success': True,
                        'message_id': resp.message_id,
                        'error': None
                    })
                else:
                    responses.append({
                        'success': False,
                        'message_id': None,
                        'error': str(resp.exception) if resp.exception else 'Unknown error'
                    })
                    failed_tokens.append(device_tokens[idx])

            return {
                'success_count': response.success_count,
                'failure_count': response.failure_count,
                'responses': responses,
                'failed_tokens': failed_tokens
            }

        except Exception as e:
            logger.error(f"Failed to send FCM multicast notification: {e}")
            return {
                'success_count': 0,
                'failure_count': len(device_tokens),
                'error': str(e)
            }

    @staticmethod
    def send_to_topic(
        topic: str,
        title: str,
        body: str,
        data: Optional[Dict] = None,
        priority: str = "high"
    ) -> Dict:
        """
        Send push notification to a topic

        Args:
            topic: FCM topic name (e.g., "parents", "class_10A")
            title: Notification title
            body: Notification body
            data: Additional data payload
            priority: Notification priority

        Returns:
            Dict with success status and message_id or error
        """
        if not FCMService.is_available():
            return {
                'success': False,
                'error': 'FCM service not available',
                'message_id': None
            }

        try:
            # Build the notification payload
            notification = messaging.Notification(
                title=title,
                body=body
            )

            # Build data payload
            data_payload = data or {}
            data_payload['timestamp'] = timezone.now().isoformat()
            data_payload = {k: str(v) for k, v in data_payload.items()}

            # Android-specific config
            android_config = messaging.AndroidConfig(
                priority=priority,
                notification=messaging.AndroidNotification(
                    sound='default',
                    click_action='FLUTTER_NOTIFICATION_CLICK'
                )
            )

            # iOS-specific config
            apns_config = messaging.APNSConfig(
                payload=messaging.APNSPayload(
                    aps=messaging.Aps(
                        sound='default',
                        badge=1
                    )
                )
            )

            # Build message
            message = messaging.Message(
                notification=notification,
                data=data_payload,
                topic=topic,
                android=android_config,
                apns=apns_config
            )

            # Send message
            response = messaging.send(message)

            logger.info(f"FCM topic notification sent to '{topic}': {response}")

            return {
                'success': True,
                'message_id': response,
                'error': None
            }

        except Exception as e:
            logger.error(f"Failed to send FCM topic notification: {e}")
            return {
                'success': False,
                'error': str(e),
                'message_id': None
            }

    @staticmethod
    def subscribe_to_topic(device_tokens: List[str], topic: str) -> Dict:
        """
        Subscribe device tokens to a topic

        Args:
            device_tokens: List of FCM device tokens
            topic: Topic name

        Returns:
            Dict with success_count and failure_count
        """
        if not FCMService.is_available():
            return {
                'success_count': 0,
                'failure_count': len(device_tokens),
                'error': 'FCM service not available'
            }

        try:
            response = messaging.subscribe_to_topic(device_tokens, topic)

            logger.info(
                f"Subscribed to topic '{topic}': {response.success_count} succeeded, "
                f"{response.failure_count} failed"
            )

            return {
                'success_count': response.success_count,
                'failure_count': response.failure_count
            }

        except Exception as e:
            logger.error(f"Failed to subscribe to topic: {e}")
            return {
                'success_count': 0,
                'failure_count': len(device_tokens),
                'error': str(e)
            }

    @staticmethod
    def unsubscribe_from_topic(device_tokens: List[str], topic: str) -> Dict:
        """
        Unsubscribe device tokens from a topic

        Args:
            device_tokens: List of FCM device tokens
            topic: Topic name

        Returns:
            Dict with success_count and failure_count
        """
        if not FCMService.is_available():
            return {
                'success_count': 0,
                'failure_count': len(device_tokens),
                'error': 'FCM service not available'
            }

        try:
            response = messaging.unsubscribe_from_topic(device_tokens, topic)

            logger.info(
                f"Unsubscribed from topic '{topic}': {response.success_count} succeeded, "
                f"{response.failure_count} failed"
            )

            return {
                'success_count': response.success_count,
                'failure_count': response.failure_count
            }

        except Exception as e:
            logger.error(f"Failed to unsubscribe from topic: {e}")
            return {
                'success_count': 0,
                'failure_count': len(device_tokens),
                'error': str(e)
            }


# ==============================================================================
# CONVENIENCE FUNCTIONS FOR COMMON NOTIFICATION SCENARIOS
# ==============================================================================

def send_absence_notification(student_name: str, parent_tokens: List[str], date: str) -> Dict:
    """
    FR54: Send notification when child is marked absent
    """
    title = f"Absence Alert: {student_name}"
    body = f"{student_name} was marked absent on {date}. Please contact the school if this is incorrect."

    data = {
        'type': 'absence_alert',
        'student_name': student_name,
        'date': date,
        'action_url': '/parent/attendance'
    }

    return FCMService.send_to_multiple_devices(
        device_tokens=parent_tokens,
        title=title,
        body=body,
        data=data,
        priority='high'
    )


def send_fee_reminder(student_name: str, parent_tokens: List[str], amount: str, due_date: str) -> Dict:
    """
    FR55: Send fee payment reminder
    """
    title = "Fee Payment Reminder"
    body = f"Fee payment of {amount} for {student_name} is due on {due_date}."

    data = {
        'type': 'fee_reminder',
        'student_name': student_name,
        'amount': amount,
        'due_date': due_date,
        'action_url': '/parent/fees'
    }

    return FCMService.send_to_multiple_devices(
        device_tokens=parent_tokens,
        title=title,
        body=body,
        data=data,
        priority='normal'
    )


def send_announcement(title: str, body: str, target_topic: str = "all_parents") -> Dict:
    """
    FR56: Admin sends announcement to all parents or specific classes

    Args:
        title: Announcement title
        body: Announcement body
        target_topic: Topic to send to (e.g., "all_parents", "class_10A")
    """
    data = {
        'type': 'announcement',
        'action_url': '/announcements'
    }

    return FCMService.send_to_topic(
        topic=target_topic,
        title=title,
        body=body,
        data=data,
        priority='normal'
    )


def send_circular_notification(title: str, circular_id: str, parent_tokens: List[str]) -> Dict:
    """
    FR57: Notify parents of new circulars and notices
    """
    notification_title = "New Circular"
    body = f"A new circular has been posted: {title}"

    data = {
        'type': 'new_circular',
        'circular_id': circular_id,
        'title': title,
        'action_url': f'/circulars/{circular_id}'
    }

    return FCMService.send_to_multiple_devices(
        device_tokens=parent_tokens,
        title=notification_title,
        body=body,
        data=data,
        priority='normal'
    )


def send_event_reminder(event_title: str, event_date: str, parent_tokens: List[str]) -> Dict:
    """
    Send reminder about upcoming school event
    """
    title = "Event Reminder"
    body = f"Reminder: {event_title} is scheduled for {event_date}."

    data = {
        'type': 'event_reminder',
        'event_title': event_title,
        'event_date': event_date,
        'action_url': '/events'
    }

    return FCMService.send_to_multiple_devices(
        device_tokens=parent_tokens,
        title=title,
        body=body,
        data=data,
        priority='normal'
    )


def send_grade_published_notification(student_name: str, exam_name: str, parent_tokens: List[str]) -> Dict:
    """
    Notify parents when exam grades are published
    """
    title = "Grades Published"
    body = f"{exam_name} results for {student_name} are now available."

    data = {
        'type': 'grades_published',
        'student_name': student_name,
        'exam_name': exam_name,
        'action_url': '/parent/grades'
    }

    return FCMService.send_to_multiple_devices(
        device_tokens=parent_tokens,
        title=title,
        body=body,
        data=data,
        priority='normal'
    )


def send_bus_arrival_notification(
    stop_name: str,
    vehicle_number: str,
    parent_tokens: List[str],
    student_name: str = None,
    eta_minutes: int = None,
    trip_id: str = None
) -> Dict:
    """
    FR104: Send notification when bus arrives at student's stop

    Args:
        stop_name: Name of the bus stop
        vehicle_number: Vehicle registration number
        parent_tokens: List of parent FCM device tokens
        student_name: Student's name (optional, for personalization)
        eta_minutes: Estimated time of arrival in minutes (optional)
        trip_id: Trip ID for tracking (optional)
    """
    if eta_minutes and eta_minutes > 0:
        title = f"Bus Approaching - {stop_name}"
        body = f"Bus {vehicle_number} will arrive at {stop_name} in approximately {eta_minutes} minutes."
    else:
        title = f"Bus Arrived - {stop_name}"
        body = f"Bus {vehicle_number} has arrived at {stop_name}."

    if student_name:
        body += f" ({student_name})"

    data = {
        'type': 'bus_arrival',
        'stop_name': stop_name,
        'vehicle_number': vehicle_number,
        'eta_minutes': str(eta_minutes) if eta_minutes else '0',
        'trip_id': trip_id if trip_id else '',
        'action_url': '/parent/transport/tracking'
    }

    return FCMService.send_to_multiple_devices(
        device_tokens=parent_tokens,
        title=title,
        body=body,
        data=data,
        priority='high'
    )


def send_bus_departure_notification(
    stop_name: str,
    vehicle_number: str,
    parent_tokens: List[str],
    student_name: str = None,
    trip_id: str = None
) -> Dict:
    """
    FR104: Send notification when bus departs from student's stop

    Args:
        stop_name: Name of the bus stop
        vehicle_number: Vehicle registration number
        parent_tokens: List of parent FCM device tokens
        student_name: Student's name (optional)
        trip_id: Trip ID for tracking (optional)
    """
    title = f"Bus Departed - {stop_name}"
    body = f"Bus {vehicle_number} has departed from {stop_name}."

    if student_name:
        body += f" ({student_name})"

    data = {
        'type': 'bus_departure',
        'stop_name': stop_name,
        'vehicle_number': vehicle_number,
        'trip_id': trip_id if trip_id else '',
        'action_url': '/parent/transport/tracking'
    }

    return FCMService.send_to_multiple_devices(
        device_tokens=parent_tokens,
        title=title,
        body=body,
        data=data,
        priority='normal'
    )


def send_bus_delay_notification(
    route_name: str,
    vehicle_number: str,
    delay_minutes: int,
    parent_tokens: List[str],
    trip_id: str = None
) -> Dict:
    """
    FR104: Send notification when bus is delayed

    Args:
        route_name: Name of the route
        vehicle_number: Vehicle registration number
        delay_minutes: Delay in minutes
        parent_tokens: List of parent FCM device tokens
        trip_id: Trip ID for tracking (optional)
    """
    title = "Bus Delayed"
    body = f"Bus {vehicle_number} on {route_name} is delayed by approximately {delay_minutes} minutes."

    data = {
        'type': 'bus_delay',
        'route_name': route_name,
        'vehicle_number': vehicle_number,
        'delay_minutes': str(delay_minutes),
        'trip_id': trip_id if trip_id else '',
        'action_url': '/parent/transport/tracking'
    }

    return FCMService.send_to_multiple_devices(
        device_tokens=parent_tokens,
        title=title,
        body=body,
        data=data,
        priority='high'
    )
