"""
Quick test to verify leave calendar and reports endpoints work.
"""
import pytest
from django.contrib.auth.models import User
from rest_framework.test import APIClient
from accounts.models import UserProfile
from tenants.models import Organization
from hr.models import (
    Department,
    Designation,
    EmployeeProfile,
    LeaveType,
    LeavePolicy,
    LeaveBalance,
    LeaveRequest,
)
from datetime import date, timedelta
from decimal import Decimal


@pytest.fixture
def org(db):
    return Organization.objects.create(name='Test School', slug='test-school', email='t@example.com')


@pytest.fixture
def api_client(org):
    """API client for testing (HR data is per school, so name the school)."""
    client = APIClient()
    client.credentials(HTTP_X_ORG_SLUG=org.slug)
    return client


def _profile(user, org, role):
    profile = UserProfile(user=user, role=role, organization=org)
    profile._skip_student_signal = True
    profile._skip_parent_signal = True
    profile.save()


@pytest.fixture
def admin_user(db, org):
    """Create a school admin."""
    user = User.objects.create_user(
        username='admin',
        email='admin@test.com',
        password='admin123'
    )
    _profile(user, org, 'school_admin')
    return user


@pytest.fixture
def staff_user_with_employee(db, org):
    """Create staff user with employee profile."""
    # Create user
    user = User.objects.create_user(
        username='staff1',
        email='staff1@test.com',
        password='staff123',
        first_name='John',
        last_name='Doe'
    )
    _profile(user, org, 'school_staff')

    # Create department and designation
    dept = Department.objects.create(
        organization=org,
        name='IT Department',
        code='IT',
        department_type='administrative'
    )

    designation = Designation.objects.create(
        organization=org,
        name='Software Engineer',
        code='SE',
        category='non_teaching',
        level=2,
        can_approve_leave=False
    )

    # Create employee profile
    employee = EmployeeProfile.all_objects.update_or_create(
        user=user,
        defaults=dict(
            organization=org,
            department=dept,
            designation=designation,
            employee_code='EMP001',
            joining_date=date.today() - timedelta(days=365),
            employment_status='active',
            employment_type='permanent',
        ),
    )[0]

    return user, employee


@pytest.fixture
def leave_type(db, org):
    """Create leave type."""
    return LeaveType.objects.create(
        organization=org,
        name='Casual Leave',
        code='CL',
        description='Casual leave for personal reasons',
        is_paid=True,
        is_applyable=True,
        color='#3B82F6'
    )


@pytest.fixture
def leave_policy(db, leave_type):
    """Create leave policy."""
    return LeavePolicy.objects.create(
        name='Casual Leave Policy',
        leave_type=leave_type,
        applicable_to_all=True,
        annual_quota=Decimal('12.0'),
        proration_method='monthly',
        accrual_type='yearly',
        carryforward_type='none',
        effective_from=date(2024, 1, 1),
        is_active=True
    )


@pytest.fixture
def approved_leave_request(db, staff_user_with_employee, leave_type, leave_policy):
    """Create an approved leave request."""
    user, employee = staff_user_with_employee

    # Create balance
    balance = LeaveBalance.objects.create(
        employee=employee,
        leave_type=leave_type,
        year=date.today().year,
        annual_quota=Decimal('12.0'),
        used=Decimal('2.0')
    )

    # Create leave request
    leave_request = LeaveRequest.objects.create(
        employee=employee,
        leave_type=leave_type,
        start_date=date.today() + timedelta(days=1),
        end_date=date.today() + timedelta(days=2),
        reason='Personal work',
        status='approved',
        submitted_at=date.today()
    )

    return leave_request


@pytest.mark.django_db
class TestLeaveCalendarEndpoint:
    """Test leave calendar endpoint."""

    def test_calendar_endpoint_authenticated(self, api_client, admin_user, approved_leave_request):
        """Test that calendar endpoint returns approved leaves."""
        # Login
        api_client.force_authenticate(user=admin_user)

        # Get calendar
        response = api_client.get('/hr/leave-requests/calendar/')

        assert response.status_code == 200
        assert isinstance(response.data, list)
        # Should have at least our approved leave
        assert len(response.data) >= 1

    def test_calendar_endpoint_with_date_filter(self, api_client, admin_user, approved_leave_request):
        """Test calendar with date filters."""
        api_client.force_authenticate(user=admin_user)

        start_date = date.today().isoformat()
        end_date = (date.today() + timedelta(days=30)).isoformat()

        response = api_client.get(
            f'/hr/leave-requests/calendar/?start_date={start_date}&end_date={end_date}'
        )

        assert response.status_code == 200
        assert isinstance(response.data, list)

    def test_calendar_endpoint_requires_auth(self, api_client):
        """Test that calendar endpoint requires authentication."""
        response = api_client.get('/hr/leave-requests/calendar/')
        assert response.status_code == 401


@pytest.mark.django_db
class TestLeaveReportsEndpoint:
    """Test leave reports endpoint."""

    def test_reports_endpoint_admin_only(self, api_client, admin_user, approved_leave_request):
        """Test that reports endpoint works for admin."""
        api_client.force_authenticate(user=admin_user)

        response = api_client.get(f'/hr/leave-requests/reports/?year={date.today().year}')

        assert response.status_code == 200
        assert 'summary' in response.data
        assert 'by_leave_type' in response.data
        assert 'by_month' in response.data

    def test_reports_endpoint_non_admin_forbidden(self, api_client, staff_user_with_employee):
        """Test that non-admin users cannot access reports."""
        user, _ = staff_user_with_employee
        api_client.force_authenticate(user=user)

        response = api_client.get(f'/hr/leave-requests/reports/?year={date.today().year}')

        assert response.status_code == 403

    def test_reports_summary_stats(self, api_client, admin_user, approved_leave_request):
        """Test that reports include summary statistics."""
        api_client.force_authenticate(user=admin_user)

        response = api_client.get(f'/hr/leave-requests/reports/?year={date.today().year}')

        assert response.status_code == 200
        summary = response.data['summary']
        assert 'total_requests' in summary
        assert 'total_days' in summary
        assert 'avg_days_per_request' in summary
        assert summary['total_requests'] >= 1


@pytest.mark.django_db
class TestLeaveExportEndpoint:
    """Test leave export endpoint."""

    def test_export_endpoint_returns_csv(self, api_client, admin_user, approved_leave_request):
        """Test that export endpoint returns CSV."""
        api_client.force_authenticate(user=admin_user)

        response = api_client.get(f'/hr/leave-requests/export_report/?year={date.today().year}')

        assert response.status_code == 200
        assert response['Content-Type'] == 'text/csv'
        assert 'attachment' in response['Content-Disposition']

    def test_export_endpoint_non_admin_forbidden(self, api_client, staff_user_with_employee):
        """Test that non-admin cannot export."""
        user, _ = staff_user_with_employee
        api_client.force_authenticate(user=user)

        response = api_client.get(f'/hr/leave-requests/export_report/?year={date.today().year}')

        assert response.status_code == 403
