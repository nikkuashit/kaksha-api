import pytest

from hr.models import Department, Designation, Holiday
from .ds_helpers import issues, run


@pytest.fixture
def admin(org_a, make_client):
    return make_client(org_a, 'school_admin')


def D(**kw):
    return {'type': 'department', **kw}


def G(**kw):
    return {'type': 'designation', **kw}


def test_create_both_kinds_with_defaults_and_generated_codes(admin, org_a):
    r, _ = run(admin, {'departments_designations': [
        D(name='Mathematics', code='MATH', category='academic', description='Maths dept'),
        D(name='Front Office'),
        G(name='Senior Teacher', level=3, category='teaching', can_approve_leave='Yes', parent_department='Mathematics'),
        G(name='Principal', code='PRIN', category='management', level=9),
    ]})
    assert r.data['datasets']['departments_designations']['create'] == 4
    math = Department.all_objects.get(organization=org_a, name='Mathematics')
    assert (math.code, math.department_type, math.is_active) == ('MATH', 'academic', True)
    assert Department.all_objects.get(organization=org_a, name='Front Office').code == 'FO'
    st = Designation.all_objects.get(organization=org_a, name='Senior Teacher')
    assert (st.level, st.category, st.can_approve_leave, st.code) == (3, 'teaching', True, 'ST')
    assert Designation.all_objects.get(organization=org_a, name='Principal').category == 'management'


def test_same_name_for_department_and_designation_is_fine(admin, org_a):
    r, _ = run(admin, {'departments_designations': [D(name='Library'), G(name='Library')]})
    assert r.data['totals']['errors'] == 0
    assert Department.all_objects.filter(organization=org_a, name='Library').count() == 1
    assert Designation.all_objects.filter(organization=org_a, name='Library').count() == 1


def test_update_unchanged_blank_keeps(admin, org_a):
    rows = [D(name='Science', code='SCI', category='academic'), G(name='Teacher', code='TCH', level=2)]
    run(admin, {'departments_designations': rows})
    r, _ = run(admin, {'departments_designations': rows}, commit=False)
    assert r.data['datasets']['departments_designations']['unchanged'] == 2
    r, _ = run(admin, {'departments_designations': [D(name='science', description='lab', is_active='No'),
                                                   G(name='TEACHER', level=4)]})
    assert r.data['datasets']['departments_designations']['update'] == 2
    s = Department.all_objects.get(organization=org_a, name='Science')
    assert (s.code, s.description, s.is_active, s.department_type) == ('SCI', 'lab', False, 'academic')
    assert Designation.all_objects.get(organization=org_a, name='Teacher').level == 4
    assert Department.all_objects.filter(organization=org_a, name__iexact='science').count() == 1


def test_validation_rules(admin, org_a):
    Department.all_objects.create(organization=org_a, name='Existing', code='EX')
    r, _ = run(admin, {'departments_designations': [
        D(name='A', code='EX'),                       # code owned by another department in the DB
        D(name='B', code='SAME'), D(name='C', code='same'),   # code clash inside the sheet
        D(name='D', category='teaching'),             # designation category on a department
        G(name='E', category='academic'),             # department category on a designation
        {'type': 'team', 'name': 'F'},                # bad type
        D(name='B'),                                  # duplicate natural key
    ]}, commit=False)
    errs = {i['row']: i['errors'][0] for i in issues(r)}
    assert set(errs) == {2, 4, 5, 6, 7, 8}
    assert 'already used by the department "Existing"' in errs[2]['message']
    assert 'row 3' in errs[4]['message']
    assert 'Choose one of' in errs[7]['message'] and 'Duplicate of row 3' in errs[8]['message']


def test_warnings_not_errors(admin, org_a):
    r, _ = run(admin, {'departments_designations': [G(name='Coach', parent_department='Nowhere'),
                                                   D(name='X', parent_department='Y', level=2)]})
    assert r.data['totals']['errors'] == 0 and r.data['totals']['warnings'] == 2
    assert Designation.all_objects.filter(organization=org_a, name='Coach').exists()


def test_bad_rows_do_not_block(admin, org_a):
    r, _ = run(admin, {'departments_designations': [D(name='Good'), D(name='', code='X'), D(name='Also good')]}, valid_only=True)
    assert Department.all_objects.filter(organization=org_a, name__in=['Good', 'Also good']).count() == 2
    assert not Department.all_objects.filter(organization=org_a, code='X').exists()


def test_tenant_isolation_same_code_other_org(admin, org_a, org_b, make_client):
    Department.all_objects.create(organization=org_b, name='Maths', code='MATH')
    r, _ = run(admin, {'departments_designations': [D(name='Maths', code='MATH')]})
    assert r.data['totals']['errors'] == 0 and r.data['datasets']['departments_designations']['create'] == 1
    assert Department.all_objects.filter(name='Maths').count() == 2
    assert 'Maths' not in admin.get('/onboarding/datasets/').content.decode()    # B's data never leaks into A's status


def test_holiday_departments_resolve_from_same_workbook(admin, org_a):
    r, _ = run(admin, {
        'departments_designations': [D(name='Primary Wing', code='PW')],
        'holidays': [{'name': 'Wing day', 'date': '2025-09-01', 'departments': 'Primary Wing'},
                     {'name': 'Bad day', 'date': '2025-09-02', 'departments': 'Ghost'}]}, valid_only=True)
    assert r.data['datasets']['holidays']['errors'] == 1
    h = Holiday.all_objects.get(organization=org_a, name='Wing day')
    assert [d.name for d in h.applicable_departments.all()] == ['Primary Wing']
    assert not Holiday.all_objects.filter(name='Bad day').exists()
    # second upload: nothing changes, the department now comes from the database
    r2, _ = run(admin, {'departments_designations': [D(name='Primary Wing', code='PW')],
                        'holidays': [{'name': 'Wing day', 'date': '2025-09-01', 'departments': 'Primary Wing'}]}, commit=False)
    assert r2.data['datasets']['holidays']['unchanged'] == 1


def test_holiday_pending_department_makes_existing_holiday_an_update(admin, org_a):
    run(admin, {'holidays': [{'name': 'Wing day', 'date': '2025-09-01'}]})
    r, _ = run(admin, {'departments_designations': [D(name='Primary Wing', code='PW')],
                       'holidays': [{'name': 'Wing day', 'date': '2025-09-01', 'departments': 'Primary Wing'}]})
    assert r.data['datasets']['holidays']['update'] == 1
    assert Holiday.all_objects.get(organization=org_a, name='Wing day').applicable_departments.count() == 1


def test_holiday_with_failed_department_row_fails_only_that_holiday(admin, org_a):
    r, done = run(admin, {'departments_designations': [D(name='Bad', code='X' * 21)],
                          'holidays': [{'name': 'H', 'date': '2025-09-01', 'departments': 'Bad'}]}, valid_only=True)
    assert r.data['datasets']['departments_designations']['errors'] == 1
    assert r.data['datasets']['holidays']['errors'] == 1     # an invalid department row is not a valid reference
    assert not Holiday.all_objects.filter(organization=org_a).exists()
