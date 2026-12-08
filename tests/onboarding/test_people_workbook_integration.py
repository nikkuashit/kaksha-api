"""One multi-sheet workbook (academic year + rooms + departments + staff + classes + holidays) uploaded and committed."""
import csv
import io

from academics.models import AcademicYear, RoomLayout, Section
from hr.models import Department, Designation, EmployeeProfile, Holiday
from .ds_helpers import BASE, sheets
from .helpers import upload


def workbook():
    return sheets(
        academic_year=[{'name': '2025-26', 'start_date': '2025-04-01', 'end_date': '2026-03-31', 'is_current': 'Yes'}],
        rooms=[{'name': 'Room 101', 'rows': 4, 'columns': 5, 'seats_per_desk': 2, 'description': 'Ground floor'},
               {'name': 'Room 102', 'rows': 3, 'columns': 4}],
        departments_designations=[
            {'type': 'department', 'name': 'Mathematics', 'code': 'MATH', 'category': 'academic'},
            {'type': 'department', 'name': 'Office', 'code': 'OFF', 'category': 'administrative'},
            {'type': 'designation', 'name': 'Principal', 'code': 'PRIN', 'category': 'management', 'level': 9,
             'can_approve_leave': 'Yes'},
            {'type': 'designation', 'name': 'Teacher', 'code': 'TCH', 'category': 'teaching', 'level': 2,
             'parent_department': 'Mathematics'}],
        staff=[
            {'employee_code': 'T001', 'first_name': 'Asha', 'last_name': 'Verma', 'role': 'teacher', 'email': 'asha@example.com',
             'phone': '9876543210', 'department': 'Mathematics', 'designation': 'Teacher', 'joining_date': '2015-06-01',
             'reports_to': 'P001', 'gender': 'female', 'date_of_birth': '1985-02-03'},
            {'employee_code': 'P001', 'first_name': 'Raj', 'last_name': 'Menon', 'role': 'school_admin',
             'department': 'Office', 'designation': 'Principal', 'joining_date': '2005-04-01'},
            {'employee_code': 'C001', 'first_name': 'Neha', 'role': 'clerk', 'department': 'Office'},
            {'employee_code': 'BAD1', 'first_name': 'Broken', 'email': 'not-an-email'}],
        classes_sections=[
            {'academic_year': '2025-26', 'grade': 'Class 5', 'section': 'A', 'class_teacher': 'T001', 'room_layout': 'Room 101',
             'room_number': '101'},
            {'academic_year': '2025-26', 'grade': 'Class 5', 'section': 'B', 'class_teacher': 'T404', 'room_layout': 'Room 102'}],
        holidays=[{'name': 'Staff day', 'date': '2025-09-05', 'departments': 'Mathematics, Office'}])


def test_multi_sheet_workbook_end_to_end(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    r = upload(admin, workbook())
    assert r.status_code == 201, r.data
    order = r.data['order']
    assert order.index('academic_year') < order.index('classes_sections')
    assert order.index('rooms') < order.index('classes_sections') and order.index('staff') < order.index('classes_sections')
    assert order.index('departments_designations') < order.index('staff') and order.index('departments_designations') < order.index('holidays')
    d = r.data['datasets']
    assert d['staff']['create'] == 3 and d['staff']['errors'] == 1
    assert d['rooms']['create'] == 2 and d['departments_designations']['create'] == 4
    assert d['classes_sections']['errors'] == 0 and d['classes_sections']['warnings'] == 1   # T404 unknown
    assert d['holidays']['create'] == 1 and d['holidays']['errors'] == 0
    # validation wrote nothing
    assert not RoomLayout.all_objects.filter(organization=org_a).exists() and not Section.objects.filter(academic_year__organization=org_a).exists()

    blocked = admin.post(f'{BASE}runs/{r.data["id"]}/commit/', {}, format='json')
    assert blocked.status_code == 409 and blocked.data['code'] == 'has_errors'

    text, last = '', None
    while True:
        last = admin.post(f'{BASE}runs/{r.data["id"]}/commit/', {'limit': 3, 'valid_only': True}, format='json')
        assert last.status_code == 200, last.data
        text += (last.data['extras'].get('staff_credentials') or {}).get('csv', '')
        if last.data['done']:
            break
    summary = last.data['commit']['summary']
    assert summary['staff'] == {'created': 3, 'updated': 0, 'unchanged': 0, 'failed': 0, 'skipped': 1}
    assert summary['rooms']['created'] == 2 and summary['classes_sections']['created'] == 2

    creds = list(csv.DictReader(io.StringIO(text)))
    assert sorted(c['employee_code'] for c in creds) == ['C001', 'P001', 'T001']
    t = EmployeeProfile.all_objects.get(organization=org_a, employee_code='T001')
    assert t.user.check_password(next(c['password'] for c in creds if c['employee_code'] == 'T001'))
    assert t.reports_to.employee_code == 'P001'                              # manager listed after the report
    assert (t.department.name, t.designation.name) == ('Mathematics', 'Teacher')
    assert Designation.all_objects.get(organization=org_a, name='Principal').can_approve_leave
    assert not Department.all_objects.filter(organization=org_a, name='Staff').exists()

    a = Section.objects.get(name='A', academic_year__organization=org_a)
    assert a.class_teacher == t.user.profile and a.room_layout.name == 'Room 101' and a.room_layout.total_seats == 40
    assert Section.objects.get(name='B', academic_year__organization=org_a).class_teacher is None
    assert AcademicYear.all_objects.get(organization=org_a).is_current
    assert sorted(x.name for x in Holiday.all_objects.get(organization=org_a, name='Staff day').applicable_departments.all()) == ['Mathematics', 'Office']

    # the same workbook again: everything valid is now unchanged and no new logins are issued
    again = upload(admin, workbook())
    for key in ('academic_year', 'rooms', 'departments_designations', 'classes_sections', 'holidays'):
        c = again.data['datasets'][key]
        assert c['create'] == 0 and c['update'] == 0, (key, c)
    assert again.data['datasets']['staff']['create'] == 0 and again.data['datasets']['staff']['update'] == 0
    assert again.data['datasets']['staff']['unchanged'] == 3

    # failed rows are downloadable and the rest of the error report is plain language
    rep = admin.get(f'{BASE}runs/{r.data["id"]}/errors/')
    assert rep.status_code == 200
