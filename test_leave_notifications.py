"""
Test script for leave notification system

Run this script to test leave workflow push notifications:
    pipenv run python test_leave_notifications.py

Prerequisites:
    - Django server running
    - FCM configured (FIREBASE_SERVICE_ACCOUNT_KEY_PATH)
    - At least one staff user and one manager with device tokens
"""

import os
import django
import sys

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kaksha.settings')
django.setup()

from django.contrib.auth.models import User
from hr.models import (
    EmployeeProfile,
    Department,
    Designation,
    LeaveType,
    LeaveRequest,
    LeaveApproval,
)
from notifications.models import DeviceToken
from notifications.fcm_service import FCMService
from datetime import date, timedelta


def test_fcm_availability():
    """Test if FCM service is available"""
    print("Testing FCM availability...")

    if FCMService.is_available():
        print("✓ FCM service is available")
        return True
    else:
        print("✗ FCM service not available")
        print("  Check FIREBASE_SERVICE_ACCOUNT_KEY_PATH in settings")
        return False


def test_device_tokens():
    """Check if there are registered device tokens"""
    print("\nChecking device tokens...")

    active_tokens = DeviceToken.objects.filter(is_active=True)
    print(f"Active device tokens: {active_tokens.count()}")

    if active_tokens.exists():
        for token in active_tokens[:3]:  # Show first 3
            print(f"  - {token.user.username} ({token.platform}): {token.token[:20]}...")
        return True
    else:
        print("✗ No active device tokens found")
        print("  Register a device token from mobile app first")
        return False


def create_test_users():
    """Create test staff and manager users"""
    print("\nCreating test users...")

    # Get or create department
    dept, _ = Department.objects.get_or_create(
        code='TEST',
        defaults={
            'name': 'Test Department',
            'description': 'For testing',
            'is_active': True
        }
    )

    # Get or create designations
    staff_desg, _ = Designation.objects.get_or_create(
        code='STAFF',
        defaults={
            'name': 'Staff',
            'level': 1,
            'can_approve_leave': False,
            'is_active': True
        }
    )

    manager_desg, _ = Designation.objects.get_or_create(
        code='MANAGER',
        defaults={
            'name': 'Manager',
            'level': 5,
            'can_approve_leave': True,
            'is_active': True
        }
    )

    # Create staff user
    staff_user, created = User.objects.get_or_create(
        username='test_staff',
        defaults={
            'first_name': 'Test',
            'last_name': 'Staff',
            'email': 'staff@test.com',
            'is_staff': True
        }
    )
    if created:
        staff_user.set_password('test123')
        staff_user.save()

    staff_profile, _ = EmployeeProfile.objects.get_or_create(
        user=staff_user,
        defaults={
            'employee_code': 'STAFF001',
            'department': dept,
            'designation': staff_desg,
            'joining_date': date.today(),
            'employment_type': 'permanent',
            'employment_status': 'active'
        }
    )

    # Create manager user
    manager_user, created = User.objects.get_or_create(
        username='test_manager',
        defaults={
            'first_name': 'Test',
            'last_name': 'Manager',
            'email': 'manager@test.com',
            'is_staff': True
        }
    )
    if created:
        manager_user.set_password('test123')
        manager_user.save()

    manager_profile, _ = EmployeeProfile.objects.get_or_create(
        user=manager_user,
        defaults={
            'employee_code': 'MGR001',
            'department': dept,
            'designation': manager_desg,
            'joining_date': date.today(),
            'employment_type': 'permanent',
            'employment_status': 'active'
        }
    )

    # Set reporting structure
    staff_profile.reports_to = manager_profile
    staff_profile.save()

    print(f"✓ Staff user: {staff_user.username}")
    print(f"✓ Manager user: {manager_user.username}")

    return staff_profile, manager_profile


def create_test_leave_type():
    """Create test leave type"""
    print("\nCreating test leave type...")

    leave_type, created = LeaveType.objects.get_or_create(
        code='TL',
        defaults={
            'name': 'Test Leave',
            'description': 'For testing notifications',
            'is_paid': True,
            'is_applyable': True,
            'is_active': True,
            'display_order': 99
        }
    )

    print(f"✓ Leave type: {leave_type.name}")
    return leave_type


def test_leave_submission(staff_profile, manager_profile, leave_type):
    """Test leave request submission notification"""
    print("\n" + "="*60)
    print("TEST 1: Leave Request Submission")
    print("="*60)

    # Create leave request
    leave_request = LeaveRequest.objects.create(
        employee=staff_profile,
        leave_type=leave_type,
        start_date=date.today() + timedelta(days=7),
        end_date=date.today() + timedelta(days=9),
        reason='Testing notification system'
    )

    print(f"Created leave request: {leave_request.id}")
    print(f"Employee: {staff_profile.full_name}")
    print(f"Dates: {leave_request.start_date} to {leave_request.end_date}")
    print(f"Total days: {leave_request.total_days}")

    # Submit the request (should trigger notification)
    print("\nSubmitting leave request...")
    leave_request.submit(user=staff_profile.user)

    print(f"✓ Leave submitted with status: {leave_request.status}")
    print(f"✓ Current approver: {leave_request.current_approver.full_name}")
    print(f"✓ Manager should receive push notification")

    return leave_request


def test_leave_approval(leave_request, manager_profile):
    """Test leave approval notification"""
    print("\n" + "="*60)
    print("TEST 2: Leave Request Approval")
    print("="*60)

    # Get the approval record
    approval = LeaveApproval.objects.filter(
        leave_request=leave_request,
        approver=manager_profile,
        status='pending'
    ).first()

    if not approval:
        print("✗ No pending approval found")
        print("  Creating approval record...")
        approval = LeaveApproval.objects.create(
            leave_request=leave_request,
            approver=manager_profile,
            sequence=1,
            status='pending'
        )

    print(f"Approval ID: {approval.id}")
    print(f"Approver: {manager_profile.full_name}")

    # Approve the request (should trigger notification)
    print("\nApproving leave request...")
    approval.approve(comments="Approved for testing")

    leave_request.refresh_from_db()
    print(f"✓ Leave approved with status: {leave_request.status}")
    print(f"✓ Employee should receive push notification")


def test_leave_rejection(staff_profile, manager_profile, leave_type):
    """Test leave rejection notification"""
    print("\n" + "="*60)
    print("TEST 3: Leave Request Rejection")
    print("="*60)

    # Create another leave request
    leave_request = LeaveRequest.objects.create(
        employee=staff_profile,
        leave_type=leave_type,
        start_date=date.today() + timedelta(days=14),
        end_date=date.today() + timedelta(days=16),
        reason='Another test request'
    )

    print(f"Created leave request: {leave_request.id}")
    leave_request.submit(user=staff_profile.user)

    # Create approval
    approval = LeaveApproval.objects.create(
        leave_request=leave_request,
        approver=manager_profile,
        sequence=1,
        status='pending'
    )

    # Reject the request (should trigger notification)
    print("\nRejecting leave request...")
    approval.reject(comments="Insufficient staffing for those dates")

    leave_request.refresh_from_db()
    print(f"✓ Leave rejected with status: {leave_request.status}")
    print(f"✓ Employee should receive push notification with rejection reason")


def test_leave_cancellation(staff_profile, manager_profile, leave_type):
    """Test leave cancellation notification"""
    print("\n" + "="*60)
    print("TEST 4: Leave Request Cancellation")
    print("="*60)

    # Create and submit leave request
    leave_request = LeaveRequest.objects.create(
        employee=staff_profile,
        leave_type=leave_type,
        start_date=date.today() + timedelta(days=21),
        end_date=date.today() + timedelta(days=23),
        reason='Will be cancelled'
    )

    print(f"Created leave request: {leave_request.id}")
    leave_request.submit(user=staff_profile.user)

    # Cancel the request
    print("\nCancelling leave request...")
    leave_request.status = 'cancelled'
    leave_request.save()

    # Trigger notification manually (since cancel is done in view)
    from hr.signals import send_leave_request_notification
    send_leave_request_notification(leave_request, 'cancelled')

    print(f"✓ Leave cancelled with status: {leave_request.status}")
    print(f"✓ Manager should receive cancellation push notification")


def cleanup_test_data():
    """Clean up test data"""
    print("\n" + "="*60)
    print("Cleanup")
    print("="*60)

    response = input("Delete test data? (y/n): ")
    if response.lower() == 'y':
        # Delete test leave requests
        deleted = LeaveRequest.objects.filter(
            leave_type__code='TL'
        ).delete()
        print(f"✓ Deleted {deleted[0]} leave requests")

        print("Test users and leave type retained for future tests")
    else:
        print("Test data retained")


def main():
    """Main test runner"""
    print("="*60)
    print("Leave Notification System Test")
    print("="*60)

    # Pre-flight checks
    if not test_fcm_availability():
        print("\n⚠ FCM not available - notifications will only be in-app")
        response = input("Continue anyway? (y/n): ")
        if response.lower() != 'y':
            sys.exit(1)

    has_tokens = test_device_tokens()
    if not has_tokens:
        print("\n⚠ No device tokens - push notifications won't be sent")
        print("  In-app notifications will still be created")
        response = input("Continue anyway? (y/n): ")
        if response.lower() != 'y':
            sys.exit(1)

    # Create test data
    staff_profile, manager_profile = create_test_users()
    leave_type = create_test_leave_type()

    # Run tests
    try:
        # Test 1: Leave submission
        leave_request = test_leave_submission(staff_profile, manager_profile, leave_type)

        # Test 2: Leave approval
        test_leave_approval(leave_request, manager_profile)

        # Test 3: Leave rejection
        test_leave_rejection(staff_profile, manager_profile, leave_type)

        # Test 4: Leave cancellation
        test_leave_cancellation(staff_profile, manager_profile, leave_type)

        print("\n" + "="*60)
        print("All tests completed!")
        print("="*60)
        print("\nCheck:")
        print("  - Mobile app for push notifications")
        print("  - In-app notifications in web/mobile app")
        print("  - Django logs for notification send results")

    except Exception as e:
        print(f"\n✗ Test failed: {e}")
        import traceback
        traceback.print_exc()

    finally:
        cleanup_test_data()


if __name__ == '__main__':
    main()
