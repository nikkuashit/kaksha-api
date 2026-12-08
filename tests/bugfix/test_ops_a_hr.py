"""HR bugs: API-HR-F03/F31/F32, API-LV-F32/F40/F41, API-SATT-F19/F20/F22/F23/F24/F28/F29."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from hr.models import (
    AttendanceOverrideRequest, Department, EmployeeProfile, LeaveBalance, LeaveRequest, StaffAttendance,
)
from tests.bugfix.ops_a_helpers import (
    make_department, make_designation, make_employee, make_holiday, make_leave_type, restrict_plan,
)
from transport.models import AttendanceLocation

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------- API-HR-F03 / SATT-F28
HR_URLS = [
    '/hr/departments/', '/hr/designations/', '/hr/employees/', '/hr/leave-types/', '/hr/leave-policies/',
    '/hr/leave-balances/', '/hr/holidays/', '/hr/staff-attendance/', '/hr/attendance-override-requests/',
    '/hr/leave-requests/',
]


@pytest.mark.parametrize('url', HR_URLS)
def test_hr_endpoints_need_the_hr_plan(org_a, make_client, url):
    """API-HR-F03 / API-SATT-F28: get_permissions overrides dropped HasFeature."""
    restrict_plan(org_a, hr=False)
    admin = make_client(org_a, 'school_admin')
    assert admin.get(url).status_code == 403


def test_hr_endpoints_work_with_the_hr_plan(org_a, make_client):
    restrict_plan(org_a, hr=True)
    admin = make_client(org_a, 'school_admin')
    assert admin.get('/hr/departments/').status_code == 200
    assert admin.get('/hr/staff-attendance/').status_code == 200


# ---------------------------------------------------------------- API-HR-F31 / F32
def _results(response):
    data = response.json()
    return data['results'] if isinstance(data, dict) and 'results' in data else data


def test_lists_show_only_own_school(org_a, org_b, make_client):
    a_dept, b_dept = make_department(org_a, 'A dept'), make_department(org_b, 'B dept')
    make_employee(org_a, department=a_dept)
    make_employee(org_b, department=b_dept)
    make_holiday(org_a, 'A holi')
    make_holiday(org_b, 'B holi')
    make_leave_type(org_a, 'A leave', 'AL')
    make_leave_type(org_b, 'B leave', 'BL')
    admin = make_client(org_a, 'school_admin')
    names = {d['name'] for d in _results(admin.get('/hr/departments/'))}
    # 'Administration' is the default department auto-created for the school's staff
    assert names - {'Administration'} == {'A dept'}
    # school A's employee + the admin's own auto-created employee record; none of school B's
    assert len(_results(admin.get('/hr/employees/'))) == 2
    assert {h['name'] for h in _results(admin.get('/hr/holidays/'))} == {'A holi'}
    assert {h['name'] for h in _results(admin.get('/hr/holidays/upcoming/'))} == {'A holi'}
    assert {t['code'] for t in _results(admin.get('/hr/leave-types/'))} == {'AL'}


def test_cannot_write_another_schools_rows(org_a, org_b, make_client):
    b_emp = make_employee(org_b)
    b_dept = make_department(org_b)
    admin = make_client(org_a, 'school_admin')
    assert admin.patch(f'/hr/employees/{b_emp.id}/', {'employment_status': 'resigned'}, format='json').status_code == 404
    assert admin.patch(f'/hr/departments/{b_dept.id}/', {'name': 'hacked'}, format='json').status_code == 404
    assert admin.delete(f'/hr/departments/{b_dept.id}/').status_code == 404
    b_dept.refresh_from_db()
    assert b_dept.name != 'hacked'


def test_cannot_reference_another_schools_rows(org_a, org_b, make_client):
    admin = make_client(org_a, 'school_admin')
    emp = make_employee(org_a)
    b_dept = make_department(org_b)
    r = admin.patch(f'/hr/employees/{emp.id}/', {'department': str(b_dept.id)}, format='json')
    assert r.status_code == 400
    # a user of another school cannot be turned into an employee of this one
    other = make_client(org_b, 'school_staff')
    r = admin.post('/hr/employees/', {
        'user_id': other.user.id, 'employee_code': 'X1', 'joining_date': '2024-01-01',
    }, format='json')
    assert r.status_code == 400


def test_codes_are_unique_per_school_not_globally(org_a, org_b, make_client):
    make_department(org_b, 'Maths', 'MATH')
    admin = make_client(org_a, 'school_admin')
    first = admin.post('/hr/departments/', {'name': 'Maths', 'code': 'MATH'}, format='json')
    assert first.status_code == 201, first.content
    assert EmployeeProfile  # imported for clarity
    dept = Department.all_objects.get(pk=first.json()['id'])
    assert dept.organization_id == org_a.id
    again = admin.post('/hr/departments/', {'name': 'Maths', 'code': 'MATH'}, format='json')
    assert again.status_code == 400  # duplicate inside the same school


def test_staff_cannot_manage_hr_config(org_a, make_client):
    staff = make_client(org_a, 'school_staff')
    assert staff.post('/hr/departments/', {'name': 'X', 'code': 'X'}, format='json').status_code == 403
    assert staff.post('/hr/holidays/', {'name': 'X', 'date': '2030-01-01'}, format='json').status_code == 403
    assert staff.post('/hr/leave-balances/adjust/', {}, format='json').status_code == 403


def test_leave_balance_adjust_is_school_scoped(org_a, org_b, make_client):
    b_emp = make_employee(org_b)
    b_type = make_leave_type(org_b)
    LeaveBalance.objects.create(employee=b_emp, leave_type=b_type, year=2026, annual_quota=Decimal('12'))
    admin = make_client(org_a, 'school_admin')
    r = admin.post('/hr/leave-balances/adjust/', {
        'employee_id': str(b_emp.id), 'leave_type_id': str(b_type.id), 'year': 2026,
        'adjustment': '5.0', 'notes': 'x',
    }, format='json')
    assert r.status_code == 404
    assert LeaveBalance.objects.get(employee=b_emp).adjustment == 0


# ---------------------------------------------------------------- API-LV-F32 / F40 / F41
def _draft(emp, lt, **kw):
    data = dict(employee=emp, leave_type=lt, start_date=date.today() + timedelta(days=10),
                end_date=date.today() + timedelta(days=11), reason='r', status='draft')
    data.update(kw)
    return LeaveRequest.objects.create(**data)


def test_owner_cannot_escalate_through_patch(org_a, make_client):
    c = make_client(org_a, 'school_staff')
    me = make_employee(org_a, c.user)
    other = make_employee(org_a)
    lt = make_leave_type(org_a)
    lr = _draft(me, lt)
    for payload in ({'status': 'approved'}, {'employee': str(other.id)}, {'current_approver': str(other.id)}):
        r = c.patch(f'/hr/leave-requests/{lr.id}/', payload, format='json')
        assert r.status_code == 400, payload
    lr.refresh_from_db()
    assert lr.status == 'draft' and lr.employee_id == me.id and lr.current_approver_id is None
    # editing the real fields still works
    ok = c.patch(f'/hr/leave-requests/{lr.id}/', {'reason': 'changed'}, format='json')
    assert ok.status_code == 200
    lr.refresh_from_db()
    assert lr.reason == 'changed'


def test_fallback_approver_never_comes_from_another_school(org_a, org_b, make_client):
    # school B has an admin employee, school A has none
    b_admin = make_client(org_b, 'school_admin')
    make_employee(org_b, b_admin.user)
    emp = make_employee(org_a)
    lr = _draft(emp, make_leave_type(org_a))
    assert lr._get_fallback_approver() is None
    assert lr.get_approval_chain() == []
    # once school A has its own admin employee, that one is used
    a_admin = make_client(org_a, 'school_admin')
    a_admin_emp = make_employee(org_a, a_admin.user)
    assert lr._get_fallback_approver() == a_admin_emp


def test_admin_leave_request_list_is_school_scoped(org_a, org_b, make_client):
    lt_a, lt_b = make_leave_type(org_a), make_leave_type(org_b)
    mine = _draft(make_employee(org_a), lt_a)
    _draft(make_employee(org_b), lt_b)
    admin = make_client(org_a, 'school_admin')
    ids = {x['id'] for x in _results(admin.get('/hr/leave-requests/'))}
    assert ids == {str(mine.id)}
    assert admin.get('/hr/leave-requests/calendar/').json() == []
    assert admin.get('/hr/leave-requests/reports/').status_code == 200


# ---------------------------------------------------------------- staff attendance
def _record(emp, status='checked_in', **kw):
    data = dict(employee=emp, date=date.today(), check_in_time=timezone.now(), status=status)
    data.update(kw)
    return StaffAttendance.objects.create(**data)


def test_manual_override_is_admin_only(org_a, make_client):
    staff = make_client(org_a, 'school_staff')
    me = make_employee(org_a, staff.user)
    rec = _record(me)
    r = staff.post(f'/hr/staff-attendance/{rec.id}/manual_override/', {'status': 'on_leave'}, format='json')
    assert r.status_code == 403
    rec.refresh_from_db()
    assert rec.status == 'checked_in'


def test_admin_override_to_absent_persists(org_a, make_client):
    """API-SATT-F22: save() used to force checked_in/out whenever check_in_time was set."""
    admin = make_client(org_a, 'school_admin')
    rec = _record(make_employee(org_a))
    r = admin.post(f'/hr/staff-attendance/{rec.id}/manual_override/',
                   {'status': 'absent', 'notes': 'was not here'}, format='json')
    assert r.status_code == 200, r.content
    rec.refresh_from_db()
    assert rec.status == 'absent'
    assert admin.get(f'/hr/staff-attendance/{rec.id}/').json()['status'] == 'absent'
    # a normal check-in/out save still derives the status
    rec2 = _record(make_employee(org_a), status='checked_in',
                   check_out_time=timezone.now() + timedelta(hours=8))
    assert rec2.status == 'checked_out'


def test_admin_report_is_admin_only_and_school_scoped(org_a, org_b, make_client):
    mine = _record(make_employee(org_a))
    _record(make_employee(org_b))
    for role in ('student', 'parent', 'school_staff'):
        assert make_client(org_a, role).get('/hr/staff-attendance/admin_report/').status_code == 403
    admin = make_client(org_a, 'school_admin')
    r = admin.get('/hr/staff-attendance/admin_report/')
    assert r.status_code == 200
    assert [x['id'] for x in r.json()['records']] == [str(mine.id)]


def test_staff_cannot_edit_or_create_attendance(org_a, make_client):
    staff = make_client(org_a, 'school_staff')
    me = make_employee(org_a, staff.user)
    other = make_employee(org_a)
    rec = _record(me, check_in_within_geofence=False)
    r = staff.patch(f'/hr/staff-attendance/{rec.id}/',
                    {'check_in_within_geofence': True, 'status': 'checked_out'}, format='json')
    assert r.status_code == 403
    rec.refresh_from_db()
    assert rec.check_in_within_geofence is False and rec.status == 'checked_in'
    r = staff.post('/hr/staff-attendance/', {'employee': str(other.id), 'date': '2030-01-01',
                                              'status': 'checked_in'}, format='json')
    assert r.status_code == 403
    assert staff.delete(f'/hr/staff-attendance/{rec.id}/').status_code == 403
    # but they can still read their own records
    assert staff.get('/hr/staff-attendance/').status_code == 200


def test_staff_sees_only_own_attendance_and_override_requests(org_a, make_client):
    staff = make_client(org_a, 'school_staff')
    me = make_employee(org_a, staff.user)
    mine = _record(me)
    _record(make_employee(org_a))
    ids = {x['id'] for x in _results(staff.get('/hr/staff-attendance/'))}
    assert ids == {str(mine.id)}
    # override requests: filing goes through the action, generic CRUD is admin-only
    r = staff.post(f'/hr/staff-attendance/{mine.id}/request_override/', {'reason': 'phone died'}, format='json')
    assert r.status_code == 201
    assert staff.post('/hr/attendance-override-requests/', {'attendance': str(mine.id), 'reason': 'x'},
                      format='json').status_code == 403
    req = AttendanceOverrideRequest.objects.get()
    assert staff.post(f'/hr/attendance-override-requests/{req.id}/review/', {'action': 'approve'},
                      format='json').status_code == 403
    admin = make_client(org_a, 'school_admin')
    assert admin.post(f'/hr/attendance-override-requests/{req.id}/review/', {'action': 'approve'},
                      format='json').status_code == 200


def test_cross_school_attendance_not_reachable(org_a, org_b, make_client):
    b_rec = _record(make_employee(org_b))
    admin = make_client(org_a, 'school_admin')
    assert admin.get(f'/hr/staff-attendance/{b_rec.id}/').status_code == 404
    assert admin.post(f'/hr/staff-attendance/{b_rec.id}/manual_override/', {'status': 'absent'},
                      format='json').status_code == 404


# ---------------------------------------------------------------- API-SATT-F29 geofence
def test_geofence_uses_own_schools_location(org_a, org_b, make_client):
    from hr.views import validate_geofence
    a_loc = AttendanceLocation.all_objects.create(organization=org_a, name='A campus', latitude=22.75,
                                                  longitude=82.75, radius_meters=500, is_primary=True)
    b_loc = AttendanceLocation.all_objects.create(organization=org_b, name='B campus', latitude=10.0,
                                                  longitude=70.0, radius_meters=500, is_primary=True)
    # saving B's primary must not unset A's primary
    a_loc.refresh_from_db()
    assert a_loc.is_primary and b_loc.is_primary
    inside_a, info = validate_geofence(22.75, 82.75, org_a)
    assert inside_a and info['location_name'] == 'A campus'
    inside_b_point, info = validate_geofence(10.0, 70.0, org_a)
    assert not inside_b_point and info['location_name'] == 'A campus'
    nothing, info = validate_geofence(22.75, 82.75, None)
    assert not nothing and 'error' in info
    admin = make_client(org_a, 'school_admin')
    names = {x['name'] for x in admin.get('/hr/staff-attendance/geo_fence/').json()['all_locations']}
    assert names == {'A campus'}
    assert {x['name'] for x in _results(admin.get('/transport/attendance-locations/'))} == {'A campus'}


def test_check_in_uses_own_schools_geofence(org_a, org_b, make_client, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    AttendanceLocation.all_objects.create(organization=org_a, name='A campus', latitude=22.75,
                                          longitude=82.75, radius_meters=500, is_primary=True)
    AttendanceLocation.all_objects.create(organization=org_b, name='B campus', latitude=10.0,
                                          longitude=70.0, radius_meters=500, is_primary=True)
    staff = make_client(org_a, 'school_staff')
    make_employee(org_a, staff.user)
    png = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==')
    r = staff.post('/hr/staff-attendance/check_in/', {'photo': png, 'latitude': '10.0', 'longitude': '70.0'},
                   format='json')
    assert r.status_code == 201, r.content
    body = r.json()
    assert body['check_in_within_geofence'] is False  # standing at school B's gate does not count
    assert body['geofence_info']['location_name'] == 'A campus'


def test_primary_attendance_location_is_200_when_unconfigured(org_a, org_b, make_client):
    staff = make_client(org_a, 'school_staff')
    r = staff.get('/transport/attendance-locations/primary/')
    assert r.status_code == 200 and r.json()['configured'] is False and 'id' not in r.json()
    AttendanceLocation.all_objects.create(organization=org_b, name='B campus', latitude=10.0,
                                          longitude=70.0, radius_meters=500, is_primary=True)
    assert staff.get('/transport/attendance-locations/primary/').json()['configured'] is False  # other school's
    AttendanceLocation.all_objects.create(organization=org_a, name='A campus', latitude=22.75,
                                          longitude=82.75, radius_meters=500, is_primary=True)
    r = staff.get('/transport/attendance-locations/primary/')
    assert r.status_code == 200 and r.json()['name'] == 'A campus'
