"""
HR Signals - Auto-create EmployeeProfile for staff users and send leave notifications
"""
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.contrib.auth.models import User  # noqa: F401
from accounts.models import UserProfile
from datetime import date


@receiver(post_save, sender=UserProfile)
def create_employee_profile_for_staff(sender, instance, created, **kwargs):
    """
    Auto-create an EmployeeProfile when a profile with a staff role
    (school_staff / school_admin) exists and belongs to a school.

    Triggered from UserProfile (not User) because the role and the school
    live on the profile, which is created after the User row. Django's
    `is_staff` flag is NOT used: it is only set for platform super admins.
    """
    from .models import EmployeeProfile, Department, Designation

    if instance.role not in ('school_staff', 'school_admin'):
        return

    # Employee data is per school: only create the profile once the user
    # belongs to one, and never look at / reuse another school's rows.
    organization = instance.organization
    if organization is None:
        return

    user = instance.user

    # Check if EmployeeProfile already exists
    if EmployeeProfile.all_objects.filter(user=user).exists():
        return

    # Get or create default department
    dept, _ = Department.all_objects.get_or_create(
        organization=organization,
        name='Administration',
        defaults={
            'code': 'ADMIN',
            'description': 'Administrative department',
            'is_active': True
        }
    )

    # Get or create default designation
    desg, _ = Designation.all_objects.get_or_create(
        organization=organization,
        name='Staff',
        defaults={
            'code': 'STAFF',
            'description': 'General staff',
            'level': 1,
            'is_active': True
        }
    )

    # Generate employee code
    employee_code = f'EMP{user.pk:04d}'

    # Ensure unique employee_code (within the school)
    counter = 1
    base_code = employee_code
    while EmployeeProfile.all_objects.filter(organization=organization, employee_code=employee_code).exists():
        employee_code = f'{base_code}-{counter}'
        counter += 1

    # Create EmployeeProfile
    EmployeeProfile.all_objects.create(
        organization=organization,
        user=user,
        employee_code=employee_code,
        department=dept,
        designation=desg,
        joining_date=date.today(),
        employment_type='permanent',
        employment_status='active'
    )


# =============================================================================
# LEAVE NOTIFICATION SIGNALS
# =============================================================================

def send_leave_request_notification(leave_request, event_type):
    """
    Send notification when leave request status changes.

    Args:
        leave_request: LeaveRequest instance
        event_type: 'submitted', 'approved', 'rejected', 'cancelled'
    """
    try:
        from notifications.models import create_notification
        from notifications.leave_notifications import (
            send_leave_submitted_notification,
            send_leave_cancelled_notification
        )

        # Determine title and body based on event type
        title_map = {
            'submitted': f"Leave Request Submitted",
            'approved': f"Leave Request Approved",
            'rejected': f"Leave Request Rejected",
            'cancelled': f"Leave Request Cancelled",
        }

        body_map = {
            'submitted': f"Your {leave_request.leave_type.name} leave request from {leave_request.start_date} to {leave_request.end_date} ({leave_request.total_days} days) has been submitted for approval.",
            'approved': f"Your {leave_request.leave_type.name} leave request from {leave_request.start_date} to {leave_request.end_date} has been approved.",
            'rejected': f"Your {leave_request.leave_type.name} leave request from {leave_request.start_date} to {leave_request.end_date} has been rejected.",
            'cancelled': f"Your {leave_request.leave_type.name} leave request from {leave_request.start_date} to {leave_request.end_date} has been cancelled.",
        }

        # Common metadata for all leave notifications
        common_metadata = {
            'leave_type': leave_request.leave_type.code,
            'start_date': str(leave_request.start_date),
            'end_date': str(leave_request.end_date),
            'total_days': str(leave_request.total_days),
            'leave_request_id': str(leave_request.id),
        }

        # Notify the employee who requested leave (for cancelled status)
        if event_type in ['approved', 'rejected', 'cancelled']:
            # Create in-app notification
            create_notification(
                user=leave_request.employee.user,
                title=title_map.get(event_type),
                body=body_map.get(event_type),
                channel='in_app',
                event_type=f'leave_{event_type}',
                related_model='hr.LeaveRequest',
                related_object_id=leave_request.id,
                priority='high' if event_type in ['approved', 'rejected'] else 'normal',
                metadata=common_metadata
            )

        # Notify approvers when leave is submitted
        if event_type == 'submitted' and leave_request.current_approver:
            approver_title = "Leave Approval Pending"
            approver_body = f"{leave_request.employee.full_name} has requested {leave_request.leave_type.name} leave from {leave_request.start_date} to {leave_request.end_date} ({leave_request.total_days} days). Please review and approve/reject."

            approver_metadata = {
                **common_metadata,
                'employee': leave_request.employee.full_name,
            }

            # Create in-app notification
            create_notification(
                user=leave_request.current_approver.user,
                title=approver_title,
                body=approver_body,
                channel='in_app',
                event_type='leave_pending_approval',
                related_model='hr.LeaveRequest',
                related_object_id=leave_request.id,
                priority='high',
                metadata=approver_metadata
            )

            # Send push notification to approver
            send_leave_submitted_notification(
                approver_user=leave_request.current_approver.user,
                employee_name=leave_request.employee.full_name,
                leave_type=leave_request.leave_type.name,
                start_date=leave_request.start_date.strftime('%B %d, %Y'),
                end_date=leave_request.end_date.strftime('%B %d, %Y'),
                total_days=str(leave_request.total_days),
                leave_request_id=str(leave_request.id)
            )

        # Notify approver when leave is cancelled
        if event_type == 'cancelled' and leave_request.current_approver:
            send_leave_cancelled_notification(
                approver_user=leave_request.current_approver.user,
                employee_name=leave_request.employee.full_name,
                leave_type=leave_request.leave_type.name,
                start_date=leave_request.start_date.strftime('%B %d, %Y'),
                end_date=leave_request.end_date.strftime('%B %d, %Y'),
                leave_request_id=str(leave_request.id)
            )

    except Exception as e:
        # Log the error but don't fail the request
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"Failed to send leave notification: {str(e)}")


def send_leave_approval_notification(leave_request, action, approver, rejection_reason=''):
    """
    Send notification after leave approval/rejection.

    Args:
        leave_request: LeaveRequest instance
        action: 'approved' or 'rejected'
        approver: EmployeeProfile who approved/rejected
        rejection_reason: Reason for rejection (optional)
    """
    try:
        from notifications.models import create_notification
        from notifications.leave_notifications import (
            send_leave_approved_notification,
            send_leave_rejected_notification
        )

        if action == 'approved':
            # Check if final approval or just one step
            is_final = leave_request.status == 'approved'
            if is_final:
                title = "Leave Request Approved"
                body = f"Your {leave_request.leave_type.name} leave request has been fully approved. You can take leave from {leave_request.start_date} to {leave_request.end_date}."
            else:
                title = "Leave Request Partially Approved"
                body = f"Your {leave_request.leave_type.name} leave request has been approved by {approver.full_name}. Awaiting further approval."

            # Send push notification
            send_leave_approved_notification(
                employee_user=leave_request.employee.user,
                leave_type=leave_request.leave_type.name,
                start_date=leave_request.start_date.strftime('%B %d, %Y'),
                end_date=leave_request.end_date.strftime('%B %d, %Y'),
                approver_name=approver.full_name,
                is_final=is_final,
                leave_request_id=str(leave_request.id)
            )

        else:
            title = "Leave Request Rejected"
            body = f"Your {leave_request.leave_type.name} leave request from {leave_request.start_date} to {leave_request.end_date} has been rejected by {approver.full_name}."

            if rejection_reason:
                body += f" Reason: {rejection_reason}"

            # Send push notification
            send_leave_rejected_notification(
                employee_user=leave_request.employee.user,
                leave_type=leave_request.leave_type.name,
                start_date=leave_request.start_date.strftime('%B %d, %Y'),
                end_date=leave_request.end_date.strftime('%B %d, %Y'),
                approver_name=approver.full_name,
                reason=rejection_reason,
                leave_request_id=str(leave_request.id)
            )

        metadata = {
            'leave_type': leave_request.leave_type.code,
            'start_date': str(leave_request.start_date),
            'end_date': str(leave_request.end_date),
            'approver': approver.full_name,
            'leave_request_id': str(leave_request.id),
        }

        if rejection_reason:
            metadata['rejection_reason'] = rejection_reason

        # Create in-app notification
        create_notification(
            user=leave_request.employee.user,
            title=title,
            body=body,
            channel='in_app',
            event_type=f'leave_{action}',
            related_model='hr.LeaveRequest',
            related_object_id=leave_request.id,
            priority='high',
            metadata=metadata
        )

    except Exception as e:
        # Log the error but don't fail the request
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"Failed to send leave approval notification: {str(e)}")
