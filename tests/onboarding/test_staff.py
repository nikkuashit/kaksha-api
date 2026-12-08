import csv
import io

import pytest
from django.contrib.auth.models import User

from accounts.models import UserProfile
from hr.models import Department, Designation, EmployeeProfile
from tenants.models import AuditLog
from .ds_helpers import BASE, issues, sheets
from .helpers import upload


@pytest.fixture
def admin(org_a, make_client):
    return make_client(org_a, 'school_admin')


def S(code, first='Asha', **kw):
    return {'employee_code': code, 'first_name': first, **kw}


def commit(client, rid, limit=2, **extra):
    """Chunk loop that also collects the credentials CSV chunks -> (last response, credential rows)."""
    text, offset, last = '', 0, None
    for _ in range(100):
        last = client.post(f'{BASE}runs/{rid}/commit/', {'limit': limit, **extra}, format='json')
        assert last.status_code == 200, last.data
        text += (last.data['extras'].get('staff_credentials') or {}).get('csv', '')
        if last.data['done']:
            break
    return last, list(csv.DictReader(io.StringIO(text)))


def up(client, rows, **extra):
    return upload(client, sheets(staff=rows), **extra)


def emp(org, code):
    return EmployeeProfile.all_objects.get(organization=org, employee_code=code)


def test_create_staff_with_login_and_credentials(admin, org_a):
    r = up(admin, [S('T001', last_name='Verma', email='asha@example.com', phone='+91 98765 43210', gender='f',
                     date_of_birth='1980-05-01', joining_date='2005-06-01', address='1 Road', city='Pune', state='MH',
                     postal_code='411001', employment_type='contract'),
                   S('T002', 'Ravi', role='clerk'), S('T003', 'Meena', role='Teacher'), S('T004', 'Om', role='school_admin')])
    assert r.data['datasets']['staff']['create'] == 4 and r.data['totals']['errors'] == 0
    assert not EmployeeProfile.all_objects.filter(organization=admin.profile.organization, employee_code='T001').exists()
    done, creds = commit(admin, r.data['id'])
    assert done.data['commit']['summary']['staff']['created'] == 4
    e = emp(org_a, 'T001')
    p = e.user.profile
    assert (e.user.first_name, e.user.last_name, e.user.email) == ('Asha', 'Verma', 'asha@example.com')
    assert (p.role, p.phone, p.gender, p.organization_id, p.employee_id) == ('school_staff', '9876543210', 'female', org_a.id, 'T001')
    assert p.must_change_password and (p.city, p.postal_code) == ('Pune', '411001')
    assert (e.joining_date.isoformat(), e.employment_type) == ('2005-06-01', 'contract')
    assert emp(org_a, 'T002').user.profile.role == 'clerk' and emp(org_a, 'T003').user.profile.role == 'school_staff'
    assert emp(org_a, 'T004').user.profile.role == 'school_admin'
    # exactly one EmployeeProfile per user (no duplicate from the hr signal), and no default dept/designation pollution
    assert EmployeeProfile.all_objects.filter(user=e.user).count() == 1
    assert e.department is None and e.designation is None
    # credentials: one row per new login, usable password
    assert sorted(c['employee_code'] for c in creds) == ['T001', 'T002', 'T003', 'T004']
    c1 = next(c for c in creds if c['employee_code'] == 'T001')
    assert c1['username'] == e.user.username and e.user.check_password(c1['password'])
    assert c1['name'] == 'Asha Verma' and c1['role'] == 'school_staff'


def test_passwords_never_stored_or_audited(admin, org_a):
    r = up(admin, [S('T001')])
    done, creds = commit(admin, r.data['id'])
    pw = creds[0]['password']
    from onboarding.models import OnboardingRun
    run = OnboardingRun.all_objects.get(pk=r.data['id'])
    blob = str(run.row_results) + str(run.commit_summary) + str(run.summary)
    assert pw not in blob
    assert pw not in ''.join(str(a.changes) for a in AuditLog.objects.all())
    # replay of a finished chunk and the detail endpoint do not return it again
    assert pw not in str(admin.get(f'{BASE}runs/{r.data["id"]}/').data)
    again = admin.post(f'{BASE}runs/{r.data["id"]}/commit/', {}, format='json')
    assert pw not in str(again.data)


def test_header_only_in_first_chunk_and_no_creds_for_update(admin, org_a):
    r = up(admin, [S('T001'), S('T002'), S('T003')])
    first = admin.post(f'{BASE}runs/{r.data["id"]}/commit/', {'limit': 2}, format='json')
    assert first.data['extras']['staff_credentials']['csv'].startswith('employee_code,')
    second = admin.post(f'{BASE}runs/{r.data["id"]}/commit/', {'limit': 2}, format='json')
    assert not second.data['extras']['staff_credentials']['csv'].startswith('employee_code,')
    r2 = up(admin, [S('T001', 'Asha2')])
    done, creds = commit(admin, r2.data['id'])
    assert creds == [] and done.data['commit']['summary']['staff']['updated'] == 1


def test_idempotent_update_unchanged_and_blank_keeps(admin, org_a):
    rows = [S('T001', last_name='V', email='a@example.com', phone='9876543210', gender='female',
              date_of_birth='1980-05-01', joining_date='2005-06-01')]
    commit(admin, up(admin, rows).data['id'])
    pw_hash = emp(org_a, 'T001').user.password
    r = up(admin, rows)
    assert r.data['datasets']['staff']['unchanged'] == 1
    r = up(admin, [S('t001', 'Asha', city='Mumbai', role='counsellor')])    # blank cells keep, code case-insensitive
    assert r.data['datasets']['staff']['update'] == 1
    done, creds = commit(admin, r.data['id'])
    e = emp(org_a, 'T001')
    assert (e.user.profile.city, e.user.profile.role, e.user.email, e.user.profile.phone) == ('Mumbai', 'counsellor', 'a@example.com', '9876543210')
    assert e.user.password == pw_hash and creds == []        # password never reset by an update
    assert EmployeeProfile.all_objects.filter(organization=org_a, employee_code__iexact='T001').count() == 1


def test_validation_rules(admin, org_a, make_client):
    other = User.objects.create_user('someone', email='taken@example.com', password='x')
    r = up(admin, [S('T1', email='bad'), S('T2', email='TAKEN@example.com'), S('T3', phone='123'),
                   S('T4', role='driver'), S('T5', date_of_birth='2090-01-01'), S('T6', email='dup@example.com'),
                   S('T7', email='DUP@example.com'), S('T8', date_of_birth='2000-01-01', joining_date='1999-01-01'),
                   S('T9', joining_date='2005-01-01', date_of_birth='1970-01-01')])
    errs = {i['row']: i['errors'][0] for i in issues(r)}
    assert set(errs) == {2, 3, 4, 5, 6, 8, 9}
    assert 'valid email' in errs[2]['message'] and 'another account' in errs[3]['message']
    assert '10-digit' in errs[4]['message'] and 'Choose one of' in errs[5]['message']
    assert 'past' in errs[6]['message'] and 'row 7' in errs[8]['message'] and 'after the date of birth' in errs[9]['message']
    assert r.data['datasets']['staff']['create'] == 2        # T6 and T9 are fine


def test_old_dates_are_accepted(admin):
    r = up(admin, [S('T1', date_of_birth='1962-03-04', joining_date='1988-07-01')])
    assert r.data['totals']['errors'] == 0


def test_required_and_duplicate_code(admin):
    r = up(admin, [{'employee_code': '', 'first_name': 'A'}, S('T1'), S('t1', 'Other'), {'employee_code': 'T2', 'first_name': ''}])
    assert r.data['datasets']['staff']['errors'] == 3


def test_duplicate_phone_is_warning(admin, org_a):
    r = up(admin, [S('T1', phone='9876543210'), S('T2', phone='98765 43210')])
    assert r.data['totals']['errors'] == 0 and r.data['totals']['warnings'] == 1


def test_department_designation_from_db_and_same_workbook(admin, org_a):
    Department.all_objects.create(organization=org_a, name='Maths', code='M')
    r = upload(admin, sheets(
        departments_designations=[{'type': 'department', 'name': 'Science', 'code': 'SC'},
                                  {'type': 'designation', 'name': 'Teacher', 'code': 'TCH'}],
        staff=[S('T1', department='maths', designation='Teacher'), S('T2', department='Science', designation='Ghost'),
               S('T3', department='Nowhere')]))
    st = r.data['datasets']['staff']
    assert st['errors'] == 0 and st['warnings'] == 2         # Ghost designation, Nowhere department
    commit(admin, r.data['id'])
    assert emp(org_a, 'T1').department.name == 'Maths' and emp(org_a, 'T1').designation.name == 'Teacher'
    assert emp(org_a, 'T2').department.name == 'Science' and emp(org_a, 'T2').designation is None
    assert emp(org_a, 'T3').department is None
    assert emp(org_a, 'T1').user.profile.department == 'Maths'
    # nothing else was created implicitly
    assert not Designation.all_objects.filter(organization=org_a, name='Ghost').exists()


def test_existing_staff_update_picks_up_department_created_in_same_run(admin, org_a):
    commit(admin, up(admin, [S('T1')]).data['id'])
    r = upload(admin, sheets(departments_designations=[{'type': 'department', 'name': 'Science', 'code': 'SC'}],
                             staff=[S('T1', department='Science')]))
    assert r.data['datasets']['staff']['update'] == 1
    commit(admin, r.data['id'])
    assert emp(org_a, 'T1').department.name == 'Science'


def test_reporting_manager_forward_and_backward_and_missing(admin, org_a):
    r = up(admin, [S('T1', reports_to='BOSS'), S('T2', reports_to='GHOST'), S('BOSS', 'Boss'), S('T4', reports_to='T4')])
    assert r.data['totals']['errors'] == 0 and r.data['totals']['warnings'] == 2
    commit(admin, r.data['id'])
    assert emp(org_a, 'T1').reports_to == emp(org_a, 'BOSS')            # manager listed after the report
    assert emp(org_a, 'T2').reports_to is None and emp(org_a, 'T4').reports_to is None
    r2 = up(admin, [S('T1', reports_to='BOSS')])
    assert r2.data['datasets']['staff']['unchanged'] == 1
    r3 = up(admin, [S('T5', reports_to='boss')])     # manager from the database
    commit(admin, r3.data['id'])
    assert emp(org_a, 'T5').reports_to == emp(org_a, 'BOSS')


def test_reporting_cycle_is_warning(admin, org_a):
    commit(admin, up(admin, [S('A'), S('B', reports_to='A')]).data['id'])
    r = up(admin, [S('A', reports_to='B')])
    assert r.data['totals']['errors'] == 0 and r.data['totals']['warnings'] == 1
    commit(admin, r.data['id'])
    assert emp(org_a, 'A').reports_to is None


def test_tenant_isolation(admin, org_a, org_b, make_client):
    b = make_client(org_b, 'school_admin')
    commit(b, up(b, [S('T001', 'BeeStaff', email='b@example.com', department='X')]).data['id'])
    # same code in school A is a brand new employee, not a conflict nor an update of B's
    r = up(admin, [S('T001', 'AeStaff', email='a@example.com')])
    assert r.data['datasets']['staff']['create'] == 1 and r.data['totals']['errors'] == 0
    commit(admin, r.data['id'])
    assert emp(org_b, 'T001').user.first_name == 'BeeStaff' and emp(org_a, 'T001').user.first_name == 'AeStaff'
    assert emp(org_a, 'T001').user.username != emp(org_b, 'T001').user.username
    # a manager code that only exists in B is not found in A
    r = up(admin, [S('T9', reports_to='T001'), S('T8', reports_to='NOPE')])
    assert r.data['totals']['warnings'] == 1
    assert admin.get(BASE + 'datasets/').data['datasets'] and 'BeeStaff' not in str(admin.get(BASE + 'datasets/').data)


def test_email_used_in_another_school_is_a_conflict(admin, org_a, org_b, make_client):
    b = make_client(org_b, 'school_admin')
    commit(b, up(b, [S('T001', email='shared@example.com')]).data['id'])
    r = up(admin, [S('T001', email='shared@example.com')])
    assert 'another account' in r.data['issues'][0]['errors'][0]['message']
    assert 'org' not in r.data['issues'][0]['errors'][0]['message'].lower().replace('another', '')


def test_cannot_touch_non_staff_or_removed_or_self(admin, org_a, make_client):
    # employee code owned by a removed employee
    commit(admin, up(admin, [S('T1')]).data['id'])
    e = emp(org_a, 'T1')
    from django.utils import timezone
    EmployeeProfile.all_objects.filter(pk=e.pk).update(deleted_at=timezone.now())
    r = up(admin, [S('T1')])
    assert 'removed earlier' in r.data['issues'][0]['errors'][0]['message']
    # the importing admin cannot demote themselves
    mine = EmployeeProfile.all_objects.get(user=admin.user)
    r = up(admin, [S(mine.employee_code, role='clerk')])
    assert 'own role' in r.data['issues'][0]['errors'][0]['message']
    assert UserProfile.objects.get(user=admin.user).role == 'school_admin'


def test_bad_row_does_not_block_others(admin, org_a):
    r = up(admin, [S('T1'), S('T2', email='bad'), S('T3')])
    done, creds = commit(admin, r.data['id'], valid_only=True)
    assert done.data['commit']['summary']['staff'] == {'created': 2, 'updated': 0, 'unchanged': 0, 'failed': 0, 'skipped': 1}
    assert len(creds) == 2
    assert not EmployeeProfile.all_objects.filter(organization=org_a, employee_code='T2').exists()


def test_failed_row_leaves_no_user_and_no_credentials(admin, org_a, monkeypatch):
    r = up(admin, [S('T1'), S('T2')])
    real = UserProfile.objects.create
    calls = {'n': 0}

    def boom(*a, **kw):
        calls['n'] += 1
        if kw.get('employee_id') == 'T1':
            raise RuntimeError('db down')
        return real(*a, **kw)
    monkeypatch.setattr(UserProfile.objects, 'create', boom)
    done, creds = commit(admin, r.data['id'])
    assert done.data['commit']['summary']['staff']['failed'] == 1
    assert [c['employee_code'] for c in creds] == ['T2']
    assert not User.objects.filter(username__icontains='t1').exists()
    assert not EmployeeProfile.all_objects.filter(organization=org_a, employee_code='T1').exists()


def test_class_teacher_resolves_from_same_workbook(admin, org_a):
    from academics.models import Section
    r = upload(admin, sheets(
        academic_year=[{'name': '2025-26', 'start_date': '2025-04-01', 'end_date': '2026-03-31', 'is_current': 'Yes'}],
        staff=[S('T001'), S('K001', role='clerk')],
        classes_sections=[{'grade': 'Class 5', 'section': 'A', 'class_teacher': 'T001'},
                          {'grade': 'Class 5', 'section': 'B', 'class_teacher': 'k001'},     # clerk: not a teacher
                          {'grade': 'Class 5', 'section': 'C', 'class_teacher': 'T999'}]))
    cs = r.data['datasets']['classes_sections']
    assert cs['errors'] == 0 and cs['warnings'] == 2
    assert r.data['order'].index('staff') < r.data['order'].index('classes_sections')
    commit(admin, r.data['id'])
    teacher = emp(org_a, 'T001').user.profile
    assert Section.objects.get(name='A', academic_year__organization=org_a).class_teacher == teacher
    assert Section.objects.get(name='B', academic_year__organization=org_a).class_teacher is None
    # re-upload is unchanged now that the teacher is in the database
    r2 = upload(admin, sheets(staff=[S('T001')], classes_sections=[{'grade': 'Class 5', 'section': 'A', 'class_teacher': 'T001'}]))
    assert r2.data['datasets']['classes_sections']['unchanged'] == 1 and r2.data['datasets']['staff']['unchanged'] == 1


def test_class_teacher_is_not_required_in_workbook(admin, org_a):
    from academics.models import Section
    commit(admin, up(admin, [S('T001')]).data['id'])
    r = upload(admin, sheets(
        academic_year=[{'name': '2025-26', 'start_date': '2025-04-01', 'end_date': '2026-03-31', 'is_current': 'Yes'}],
        classes_sections=[{'grade': 'Class 5', 'section': 'A', 'class_teacher': 'T001'}]))
    assert r.data['totals']['warnings'] == 0
    commit(admin, r.data['id'])
    assert Section.objects.get(name='A', academic_year__organization=org_a).class_teacher_id


@pytest.mark.parametrize('role', ['school_staff', 'parent', 'counsellor', 'clerk', 'accountant', 'nurse', 'driver'])
def test_only_school_admin_may_import_staff(org_a, make_client, role):
    c = make_client(org_a, role)
    assert upload(c, sheets(staff=[S('T1')])).status_code == 403


def test_staff_sheet_in_template_and_status(admin, org_a):
    d = {x['key']: x for x in admin.get(BASE + 'datasets/').data['datasets']}
    assert d['staff']['existing_count'] >= 0 and d['staff']['columns'][0]['name'] == 'employee_code'
    assert admin.get(BASE + 'datasets/staff/template/').status_code == 200
