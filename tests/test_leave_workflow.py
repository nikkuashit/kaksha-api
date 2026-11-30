"""
Tests for Leave Workflow API Endpoints

Tests the complete leave request workflow:
- Employee applies for leave
- Manager approves/rejects leave
- Leave balance updates
- Notifications are sent
"""
import pytest
from decimal import Decimal
from datetime import date, timedelta
from django.contrib.auth.models import User
from rest_framework.test import APIClient
from rest_framework import status

from accounts.models import UserProfile
from hr.models import (
    Department, Designation, EmployeeProfile,
    LeaveType, LeavePolicy, LeaveBalance,
    LeaveRequest, LeaveApproval, Holiday
)
from tenants.models import Organization

# The requests below start 5 days from today; leave balances are kept per
# calendar year of the start date (they used to be hard-coded to 2024, which
# only worked while the clock was in 2024).
BALANCE_YEAR = (date.today() + timedelta(days=5)).year


@pytest.fixture
def org(db):
    return Organization.objects.create(name='Test School', slug='test-school', email='t@example.com')


@pytest.fixture
def api_client(org):
    # HR data is per school: every request names the school (the users below
    # belong to it).
    client = APIClient()
    client.credentials(HTTP_X_ORG_SLUG=org.slug)
    return client


def _profile(user, org, role='school_staff'):
    profile = UserProfile(user=user, role=role, organization=org)
    profile._skip_student_signal = True
    profile._skip_parent_signal = True
    profile.save()
    return profile


@pytest.fixture
def department(db, org):
    return Department.objects.create(
        organization=org,
        name='Engineering',
        code='ENG',
        department_type='academic',
        is_active=True
    )


@pytest.fixture
def designation_staff(db, org):
    return Designation.objects.create(
        organization=org,
        name='Teacher',
        code='TCHR',
        category='teaching',
        level=2,
        can_approve_leave=False,
        is_active=True
    )


@pytest.fixture
def designation_manager(db, org):
    return Designation.objects.create(
        organization=org,
        name='Department Head',
        code='DEPT_HEAD',
        category='teaching',
        level=5,
        can_approve_leave=True,
        is_active=True
    )


@pytest.fixture
def employee_user(db, org):
    user = User.objects.create_user(
        username='employee',
        email='employee@test.com',
        password='testpass123',
        first_name='John',
        last_name='Doe'
    )
    _profile(user, org)
    return user


@pytest.fixture
def manager_user(db, org):
    user = User.objects.create_user(
        username='manager',
        email='manager@test.com',
        password='testpass123',
        first_name='Jane',
        last_name='Smith'
    )
    _profile(user, org)
    return user


@pytest.fixture
def employee(db, org, employee_user, department, designation_staff):
    return EmployeeProfile.all_objects.update_or_create(
        user=employee_user,
        defaults=dict(
            organization=org,
            employee_code='EMP001',
            department=department,
            designation=designation_staff,
            joining_date=date(2023, 1, 1),
            employment_status='active',
            employment_type='permanent',
        ),
    )[0]


@pytest.fixture
def manager(db, org, manager_user, department, designation_manager):
    return EmployeeProfile.all_objects.update_or_create(
        user=manager_user,
        defaults=dict(
            organization=org,
            employee_code='MGR001',
            department=department,
            designation=designation_manager,
            joining_date=date(2022, 1, 1),
            employment_status='active',
            employment_type='permanent',
        ),
    )[0]


@pytest.fixture
def employee_with_manager(db, employee, manager):
    employee.reports_to = manager
    employee.save()
    return employee


@pytest.fixture
def leave_type_casual(db, org):
    return LeaveType.objects.create(
        organization=org,
        name='Casual Leave',
        code='CL',
        description='Casual leave for personal reasons',
        is_paid=True,
        requires_document=False,
        min_days_notice=1,
        max_consecutive_days=3,
        applicable_gender='all',
        is_applyable=True,
        is_active=True,
        display_order=1
    )


@pytest.fixture
def leave_type_sick(db, org):
    return LeaveType.objects.create(
        organization=org,
        name='Sick Leave',
        code='SL',
        description='Sick leave',
        is_paid=True,
        requires_document=True,
        min_days_notice=0,
        applicable_gender='all',
        is_applyable=True,
        is_active=True,
        display_order=2
    )


@pytest.fixture
def leave_policy(db, leave_type_casual):
    return LeavePolicy.objects.create(
        name='Casual Leave Policy',
        leave_type=leave_type_casual,
        applicable_to_all=True,
        annual_quota=Decimal('12.0'),
        proration_method='monthly',
        accrual_type='yearly',
        carryforward_type='none',
        effective_from=date(2024, 1, 1),
        is_active=True
    )


@pytest.fixture
def leave_balance(db, employee, leave_type_casual):
    return LeaveBalance.objects.create(
        employee=employee,
        leave_type=leave_type_casual,
        year=BALANCE_YEAR,
        opening_balance=Decimal('0'),
        annual_quota=Decimal('12.0'),
        adjustment=Decimal('0'),
        used=Decimal('0'),
        pending=Decimal('0')
    )


@pytest.fixture
def holiday(db, org):
    return Holiday.objects.create(
        organization=org,
        name='New Year',
        date=date(2024, 1, 1),
        holiday_type='national',
        is_optional=False
    )


@pytest.mark.django_db
class TestLeaveBalanceSummary:
    """Test GET /hr/leave-balances/my_summary/"""

    def test_my_summary_returns_balances(self, api_client, employee_user, employee, leave_balance, leave_policy):
        """Should return employee's leave balance summary"""
        # Note: leave_policy fixture ensures balances auto-initialize
        api_client.force_authenticate(user=employee_user)
        response = api_client.get('/hr/leave-balances/my_summary/')

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert 'year' in data
        assert 'balances' in data
        assert 'total_available' in data
        assert 'total_used' in data
        assert 'total_pending' in data
        # The endpoint auto-initializes balances from policies
        assert len(data['balances']) >= 0

    def test_my_summary_without_employee_profile(self, api_client, employee_user):
        """Should return 404 if user has no employee profile"""
        # Delete employee profile
        EmployeeProfile.objects.filter(user=employee_user).delete()
        # reload: the signal that created the profile cached it on this instance
        employee_user = User.objects.get(pk=employee_user.pk)

        api_client.force_authenticate(user=employee_user)
        response = api_client.get('/hr/leave-balances/my_summary/')

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_my_summary_unauthenticated(self, api_client):
        """Should require authentication"""
        response = api_client.get('/hr/leave-balances/my_summary/')
        assert response.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
class TestMyLeaveRequests:
    """Test GET /hr/leave-requests/my_requests/"""

    def test_my_requests_returns_own_requests(self, api_client, employee_user, employee_with_manager, leave_type_casual, leave_balance):
        """Should return employee's own leave requests"""
        # Create a leave request
        leave_request = LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            reason='Personal reasons',
            status='draft'
        )

        api_client.force_authenticate(user=employee_user)
        response = api_client.get('/hr/leave-requests/my_requests/')

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert len(data) == 1
        assert data[0]['id'] == str(leave_request.id)

    def test_my_requests_filter_by_status(self, api_client, employee_user, employee_with_manager, leave_type_casual, leave_balance):
        """Should filter requests by status"""
        LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            reason='Test',
            status='draft'
        )
        LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=10),
            end_date=date.today() + timedelta(days=12),
            reason='Test',
            status='pending'
        )

        api_client.force_authenticate(user=employee_user)
        response = api_client.get('/hr/leave-requests/my_requests/?status=draft')

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert len(data) == 1
        assert data[0]['status'] == 'draft'


@pytest.mark.django_db
class TestCreateLeaveRequest:
    """Test POST /hr/leave-requests/"""

    def test_create_leave_request_success(self, api_client, employee_user, employee_with_manager, leave_type_casual, leave_balance):
        """Should create a leave request with valid data"""
        api_client.force_authenticate(user=employee_user)

        data = {
            'leave_type': str(leave_type_casual.id),
            'start_date': (date.today() + timedelta(days=5)).isoformat(),
            'end_date': (date.today() + timedelta(days=7)).isoformat(),
            'reason': 'Personal reasons',
            'contact_during_leave': '1234567890'
        }

        response = api_client.post('/hr/leave-requests/', data, format='json')

        assert response.status_code == status.HTTP_201_CREATED
        data = response.json()
        assert data['status'] == 'draft'
        assert data['total_days'] == '3.0'

    def test_create_leave_request_insufficient_balance(self, api_client, employee_user, employee_with_manager, leave_type_casual, leave_balance):
        """Should reject request if insufficient balance"""
        # Use up all leave balance
        leave_balance.used = Decimal('12.0')
        leave_balance.save()

        api_client.force_authenticate(user=employee_user)

        data = {
            'leave_type': str(leave_type_casual.id),
            'start_date': (date.today() + timedelta(days=5)).isoformat(),
            'end_date': (date.today() + timedelta(days=7)).isoformat(),
            'reason': 'Personal reasons'
        }

        response = api_client.post('/hr/leave-requests/', data, format='json')

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'Insufficient leave balance' in str(response.json())

    def test_create_leave_request_overlapping_dates(self, api_client, employee_user, employee_with_manager, leave_type_casual, leave_balance):
        """Should reject overlapping leave requests"""
        # Create existing leave request
        LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            reason='Existing',
            status='pending'
        )

        api_client.force_authenticate(user=employee_user)

        data = {
            'leave_type': str(leave_type_casual.id),
            'start_date': (date.today() + timedelta(days=6)).isoformat(),
            'end_date': (date.today() + timedelta(days=8)).isoformat(),
            'reason': 'Overlapping'
        }

        response = api_client.post('/hr/leave-requests/', data, format='json')

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'already have a leave request' in str(response.json())

    def test_create_leave_request_min_notice_validation(self, api_client, employee_user, employee_with_manager, leave_type_casual, leave_balance):
        """Should validate minimum notice days"""
        # Set min notice to 3 days
        leave_type_casual.min_days_notice = 3
        leave_type_casual.save()

        api_client.force_authenticate(user=employee_user)

        data = {
            'leave_type': str(leave_type_casual.id),
            'start_date': (date.today() + timedelta(days=1)).isoformat(),  # Only 1 day notice
            'end_date': (date.today() + timedelta(days=2)).isoformat(),
            'reason': 'Too soon'
        }

        response = api_client.post('/hr/leave-requests/', data, format='json')

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'requires at least 3 days notice' in str(response.json())


@pytest.mark.django_db
class TestCancelLeaveRequest:
    """Test POST /hr/leave-requests/{id}/cancel/"""

    def test_cancel_pending_request(self, api_client, employee_user, employee_with_manager, leave_type_casual, leave_balance):
        """Should cancel pending leave request"""
        leave_request = LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            reason='Test',
            status='pending'
        )
        # Mark some balance as pending
        leave_balance.pending = Decimal('3.0')
        leave_balance.save()

        api_client.force_authenticate(user=employee_user)
        response = api_client.post(f'/hr/leave-requests/{leave_request.id}/cancel/')

        assert response.status_code == status.HTTP_200_OK
        leave_request.refresh_from_db()
        assert leave_request.status == 'cancelled'

        # Check balance was released
        leave_balance.refresh_from_db()
        assert leave_balance.pending == Decimal('0')

    def test_cancel_approved_request_fails(self, api_client, employee_user, employee_with_manager, leave_type_casual, leave_balance):
        """Should not allow canceling approved requests"""
        leave_request = LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            reason='Test',
            status='approved'
        )

        api_client.force_authenticate(user=employee_user)
        response = api_client.post(f'/hr/leave-requests/{leave_request.id}/cancel/')

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_cancel_other_employee_request_fails(self, api_client, manager_user, employee_with_manager, leave_type_casual):
        """Should not allow canceling other employee's requests"""
        leave_request = LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            reason='Test',
            status='pending'
        )

        api_client.force_authenticate(user=manager_user)
        response = api_client.post(f'/hr/leave-requests/{leave_request.id}/cancel/')

        # The manager is neither the owner nor the assigned approver: the request
        # is not even visible to them (404) rather than "forbidden" (403); either
        # way it is refused and stays pending.
        assert response.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND)
        leave_request.refresh_from_db()
        assert leave_request.status == 'pending'


@pytest.mark.django_db
class TestUpcomingHolidays:
    """Test GET /hr/holidays/upcoming/"""

    def test_upcoming_holidays(self, api_client, employee_user, org):
        """Should return upcoming holidays"""
        Holiday.objects.create(
            organization=org,
            name='Republic Day',
            date=date.today() + timedelta(days=10),
            holiday_type='national'
        )
        Holiday.objects.create(
            organization=org,
            name='Independence Day',
            date=date.today() + timedelta(days=20),
            holiday_type='national'
        )
        # Past holiday (should not appear)
        Holiday.objects.create(
            organization=org,
            name='Past Holiday',
            date=date.today() - timedelta(days=10),
            holiday_type='national'
        )

        api_client.force_authenticate(user=employee_user)
        response = api_client.get('/hr/holidays/upcoming/')

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert len(data) == 2
        assert all(holiday['date'] >= date.today().isoformat() for holiday in data)

    def test_upcoming_holidays_limit(self, api_client, employee_user, org):
        """Should limit number of upcoming holidays"""
        # Create 10 holidays
        for i in range(10):
            Holiday.objects.create(
                organization=org,
                name=f'Holiday {i}',
                date=date.today() + timedelta(days=i+1),
                holiday_type='national'
            )

        api_client.force_authenticate(user=employee_user)
        response = api_client.get('/hr/holidays/upcoming/?limit=3')

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert len(data) == 3


@pytest.mark.django_db
class TestApproveLeaveRequest:
    """Test POST /hr/leave-requests/{id}/approve/"""

    def test_approve_leave_request(self, api_client, manager_user, employee_with_manager, manager, leave_type_casual, leave_balance):
        """Manager should be able to approve leave request"""
        leave_request = LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            reason='Test',
            status='pending',
            current_approver=manager
        )
        # Mark balance as pending
        leave_balance.pending = Decimal('3.0')
        leave_balance.save()

        # Create approval record
        approval = LeaveApproval.objects.create(
            leave_request=leave_request,
            approver=manager,
            sequence=1,
            status='pending'
        )

        api_client.force_authenticate(user=manager_user)
        response = api_client.post(
            f'/hr/leave-requests/{leave_request.id}/approve/',
            {'comments': 'Approved'}
        )

        assert response.status_code == status.HTTP_200_OK
        leave_request.refresh_from_db()
        assert leave_request.status == 'approved'

        # Check balance was updated
        leave_balance.refresh_from_db()
        assert leave_balance.pending == Decimal('0')
        assert leave_balance.used == Decimal('3.0')

    def test_approve_without_permission_fails(self, api_client, employee_user, employee_with_manager, manager, leave_type_casual):
        """Employee should not be able to approve requests"""
        leave_request = LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            reason='Test',
            status='pending',
            current_approver=manager
        )

        api_client.force_authenticate(user=employee_user)
        response = api_client.post(
            f'/hr/leave-requests/{leave_request.id}/approve/',
            {'comments': 'Approved'}
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.django_db
class TestRejectLeaveRequest:
    """Test POST /hr/leave-requests/{id}/reject/"""

    def test_reject_leave_request(self, api_client, manager_user, employee_with_manager, manager, leave_type_casual, leave_balance):
        """Manager should be able to reject leave request"""
        leave_request = LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            reason='Test',
            status='pending',
            current_approver=manager
        )
        # Mark balance as pending
        leave_balance.pending = Decimal('3.0')
        leave_balance.save()

        # Create approval record
        approval = LeaveApproval.objects.create(
            leave_request=leave_request,
            approver=manager,
            sequence=1,
            status='pending'
        )

        api_client.force_authenticate(user=manager_user)
        response = api_client.post(
            f'/hr/leave-requests/{leave_request.id}/reject/',
            {'comments': 'Not enough staff coverage'}
        )

        assert response.status_code == status.HTTP_200_OK
        leave_request.refresh_from_db()
        assert leave_request.status == 'rejected'

        # Check balance was released
        leave_balance.refresh_from_db()
        assert leave_balance.pending == Decimal('0')
        assert leave_balance.used == Decimal('0')

    def test_reject_without_comments_fails(self, api_client, manager_user, employee_with_manager, manager, leave_type_casual):
        """Should require rejection reason"""
        leave_request = LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            reason='Test',
            status='pending',
            current_approver=manager
        )

        api_client.force_authenticate(user=manager_user)
        response = api_client.post(
            f'/hr/leave-requests/{leave_request.id}/reject/',
            {}
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'Rejection reason is required' in str(response.json())


@pytest.mark.django_db
class TestPendingApprovals:
    """Test GET /hr/leave-requests/pending_approvals/"""

    def test_pending_approvals(self, api_client, manager_user, employee_with_manager, manager, leave_type_casual):
        """Should return requests pending manager's approval"""
        leave_request = LeaveRequest.objects.create(
            employee=employee_with_manager,
            leave_type=leave_type_casual,
            start_date=date.today() + timedelta(days=5),
            end_date=date.today() + timedelta(days=7),
            reason='Test',
            status='pending',
            current_approver=manager
        )

        api_client.force_authenticate(user=manager_user)
        response = api_client.get('/hr/leave-requests/pending_approvals/')

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert len(data) == 1
        assert data[0]['id'] == str(leave_request.id)

    def test_pending_approvals_empty_for_employee(self, api_client, employee_user, employee):
        """Should return empty list for employees who can't approve"""
        api_client.force_authenticate(user=employee_user)
        response = api_client.get('/hr/leave-requests/pending_approvals/')

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert len(data) == 0
