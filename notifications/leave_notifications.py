"""
Leave Notification Utilities

Provides utility functions for sending leave-related push notifications.
Follows the same pattern as FCM service convenience functions.
"""

import logging
from typing import List, Dict, Optional
from .fcm_service import FCMService
from .models import DeviceToken

logger = logging.getLogger(__name__)


def send_leave_submitted_notification(
    approver_user,
    employee_name: str,
    leave_type: str,
    start_date: str,
    end_date: str,
    total_days: str,
    leave_request_id: str
) -> Dict:
    """
    Send push notification when leave is submitted to approver.

    Args:
        approver_user: User who needs to approve
        employee_name: Name of employee requesting leave
        leave_type: Type of leave (e.g., "Casual Leave")
        start_date: Leave start date (formatted string)
        end_date: Leave end date (formatted string)
        total_days: Total number of days
        leave_request_id: UUID of leave request

    Returns:
        Dict with FCM send result
    """
    title = "New Leave Request"
    body = f"{employee_name} has requested {total_days} days {leave_type} from {start_date} to {end_date}"

    data = {
        'type': 'leave_pending_approval',
        'screen': '/leave/approvals',
        'leave_request_id': str(leave_request_id),
        'employee_name': employee_name,
        'leave_type': leave_type,
        'start_date': start_date,
        'end_date': end_date,
        'total_days': str(total_days),
    }

    return _send_leave_notification_to_user(
        user=approver_user,
        title=title,
        body=body,
        data=data,
        priority='high'
    )


def send_leave_approved_notification(
    employee_user,
    leave_type: str,
    start_date: str,
    end_date: str,
    approver_name: str,
    is_final: bool,
    leave_request_id: str
) -> Dict:
    """
    Send push notification when leave is approved.

    Args:
        employee_user: User whose leave was approved
        leave_type: Type of leave
        start_date: Leave start date (formatted string)
        end_date: Leave end date (formatted string)
        approver_name: Name of approver
        is_final: Whether this is final approval
        leave_request_id: UUID of leave request

    Returns:
        Dict with FCM send result
    """
    if is_final:
        title = "Leave Approved"
        body = f"Your {leave_type} leave from {start_date} to {end_date} has been approved"
    else:
        title = "Leave Partially Approved"
        body = f"Your {leave_type} leave has been approved by {approver_name}. Awaiting further approval."

    data = {
        'type': 'leave_approved',
        'screen': '/leave',
        'leave_request_id': str(leave_request_id),
        'leave_type': leave_type,
        'start_date': start_date,
        'end_date': end_date,
        'approver': approver_name,
        'is_final': str(is_final),
    }

    return _send_leave_notification_to_user(
        user=employee_user,
        title=title,
        body=body,
        data=data,
        priority='high'
    )


def send_leave_rejected_notification(
    employee_user,
    leave_type: str,
    start_date: str,
    end_date: str,
    approver_name: str,
    reason: str,
    leave_request_id: str
) -> Dict:
    """
    Send push notification when leave is rejected.

    Args:
        employee_user: User whose leave was rejected
        leave_type: Type of leave
        start_date: Leave start date (formatted string)
        end_date: Leave end date (formatted string)
        approver_name: Name of approver who rejected
        reason: Rejection reason
        leave_request_id: UUID of leave request

    Returns:
        Dict with FCM send result
    """
    title = "Leave Rejected"
    body = f"Your {leave_type} leave request has been rejected by {approver_name}"

    if reason:
        body += f". Reason: {reason}"

    data = {
        'type': 'leave_rejected',
        'screen': '/leave',
        'leave_request_id': str(leave_request_id),
        'leave_type': leave_type,
        'start_date': start_date,
        'end_date': end_date,
        'approver': approver_name,
        'reason': reason or '',
    }

    return _send_leave_notification_to_user(
        user=employee_user,
        title=title,
        body=body,
        data=data,
        priority='high'
    )


def send_leave_cancelled_notification(
    approver_user,
    employee_name: str,
    leave_type: str,
    start_date: str,
    end_date: str,
    leave_request_id: str
) -> Dict:
    """
    Send push notification when leave is cancelled by employee.

    Args:
        approver_user: User who was approver (to notify them)
        employee_name: Name of employee who cancelled
        leave_type: Type of leave
        start_date: Leave start date (formatted string)
        end_date: Leave end date (formatted string)
        leave_request_id: UUID of leave request

    Returns:
        Dict with FCM send result
    """
    title = "Leave Request Cancelled"
    body = f"{employee_name} has cancelled their {leave_type} leave request ({start_date} to {end_date})"

    data = {
        'type': 'leave_cancelled',
        'screen': '/leave/approvals',
        'leave_request_id': str(leave_request_id),
        'employee_name': employee_name,
        'leave_type': leave_type,
        'start_date': start_date,
        'end_date': end_date,
    }

    return _send_leave_notification_to_user(
        user=approver_user,
        title=title,
        body=body,
        data=data,
        priority='normal'
    )


# =============================================================================
# INTERNAL HELPER FUNCTIONS
# =============================================================================

def _send_leave_notification_to_user(
    user,
    title: str,
    body: str,
    data: Dict,
    priority: str = 'high'
) -> Dict:
    """
    Internal helper to send push notification to a user's devices.

    Args:
        user: Django User instance
        title: Notification title
        body: Notification body
        data: Data payload dictionary
        priority: Notification priority

    Returns:
        Dict with success_count, failure_count, and error if any
    """
    if not FCMService.is_available():
        logger.debug("FCM not available, skipping push notification")
        return {
            'success_count': 0,
            'failure_count': 0,
            'error': 'FCM service not available'
        }

    try:
        # Get active device tokens for the user
        device_tokens = list(
            DeviceToken.objects.filter(
                user=user,
                is_active=True
            ).values_list('token', flat=True)
        )

        if not device_tokens:
            logger.debug(f"No active device tokens for user {user.username}")
            return {
                'success_count': 0,
                'failure_count': 0,
                'error': 'No active device tokens'
            }

        # Send to all user's devices
        result = FCMService.send_to_multiple_devices(
            device_tokens=device_tokens,
            title=title,
            body=body,
            data=data,
            priority=priority
        )

        logger.info(
            f"Sent leave notification to {user.username}: "
            f"{result.get('success_count', 0)} succeeded, "
            f"{result.get('failure_count', 0)} failed"
        )

        # Update device token status based on results
        _update_device_token_status(result, device_tokens)

        return result

    except Exception as e:
        logger.error(f"Failed to send leave push notification: {str(e)}")
        return {
            'success_count': 0,
            'failure_count': len(device_tokens) if 'device_tokens' in locals() else 0,
            'error': str(e)
        }


def _update_device_token_status(result: Dict, device_tokens: List[str]):
    """
    Update device token status based on FCM send results.

    Args:
        result: FCM send result dictionary
        device_tokens: List of device tokens that were sent to
    """
    try:
        # Mark failed tokens
        if 'failed_tokens' in result:
            for failed_token in result.get('failed_tokens', []):
                try:
                    token_obj = DeviceToken.objects.get(token=failed_token)
                    token_obj.record_failure(
                        error_message="Failed to send leave notification"
                    )
                except DeviceToken.DoesNotExist:
                    pass

        # Mark successful tokens
        if result.get('success_count', 0) > 0:
            successful_tokens = [
                token for token in device_tokens
                if token not in result.get('failed_tokens', [])
            ]
            for success_token in successful_tokens:
                try:
                    token_obj = DeviceToken.objects.get(token=success_token)
                    token_obj.record_success()
                except DeviceToken.DoesNotExist:
                    pass

    except Exception as e:
        logger.error(f"Failed to update device token status: {str(e)}")
