"""New staff must get an EmployeeProfile even though they no longer have Django is_staff."""
import pytest

from hr.models import EmployeeProfile


@pytest.mark.parametrize('role', ['school_staff', 'school_admin'])
def test_staff_roles_get_employee_profile(org_a, make_client, role):
    client = make_client(org_a, role)
    assert client.user.is_staff is False
    emp = EmployeeProfile.all_objects.get(user=client.user)
    assert emp.organization_id == org_a.id


@pytest.mark.parametrize('role', ['parent', 'student', 'super_admin'])
def test_other_roles_do_not(org_a, make_client, role):
    client = make_client(org_a, role)
    assert not EmployeeProfile.all_objects.filter(user=client.user).exists()
