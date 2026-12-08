"""/hr/employees/ is HR-admin only; other staff get a minimal directory; parents/students nothing."""
import pytest

from tests.bugfix.ops_a_helpers import make_employee

pytestmark = pytest.mark.django_db
SENSITIVE = {'exit_reason', 'resignation_date', 'email', 'reports_to', 'salary', 'phone', 'address'}


def rows(r):
    d = r.json()
    return d['results'] if isinstance(d, dict) and 'results' in d else d


@pytest.fixture
def staff_member(org_a):
    return make_employee(org_a, exit_reason='resigned for personal reasons')


@pytest.mark.parametrize('role', ['parent', 'student', 'driver'])
def test_non_staff_roles_get_nothing(org_a, make_client, staff_member, role):
    c = make_client(org_a, role)
    assert c.get('/hr/employees/').status_code == 403
    assert c.get(f'/hr/employees/{staff_member.id}/').status_code == 403
    assert c.get(f'/hr/employees/{staff_member.id}/hierarchy/').status_code == 403


@pytest.mark.parametrize('role', ['school_staff', 'clerk', 'accountant', 'counsellor', 'nurse'])
def test_staff_roles_get_minimal_directory(org_a, make_client, staff_member, role):
    c = make_client(org_a, role)
    r = c.get('/hr/employees/')
    assert r.status_code == 200
    data = rows(r)
    assert any(e['id'] == str(staff_member.id) for e in data)
    for e in data:
        assert not (SENSITIVE & set(e)), e
        assert {'id', 'employee_code', 'full_name'} <= set(e)  # what the visitor check-in picker uses
    # someone else's full record is not readable
    assert c.get(f'/hr/employees/{staff_member.id}/').status_code == 404
    assert c.get(f'/hr/employees/{staff_member.id}/hierarchy/').status_code == 404


def test_staff_can_read_own_record_and_not_inactive(org_a, make_client, staff_member):
    c = make_client(org_a, 'school_staff')
    mine = make_employee(org_a, user=c.user)
    assert c.get(f'/hr/employees/{mine.id}/').status_code == 200
    assert c.get('/hr/employees/my_profile/').status_code == 200
    gone = make_employee(org_a, employment_status='resigned')
    assert all(e['id'] != str(gone.id) for e in rows(c.get('/hr/employees/?status=resigned')))


def test_admin_sees_full_record_and_tenancy(org_a, org_b, make_client, staff_member):
    admin = make_client(org_a, 'school_admin')
    r = admin.get(f'/hr/employees/{staff_member.id}/')
    assert r.status_code == 200 and r.json()['exit_reason'] == 'resigned for personal reasons'
    assert 'exit_reason' in rows(admin.get('/hr/employees/'))[0]
    other = make_client(org_b, 'school_staff')
    assert all(e['id'] != str(staff_member.id) for e in rows(other.get('/hr/employees/')))
