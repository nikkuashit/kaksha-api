"""Onboarding datasets `students` and `parents` (they drive academics.student_import)."""
import csv
import io

import pytest
from django.contrib.auth.models import User

from academics import student_import as si
from academics.models import Parent, Student, StudentEnrollment, StudentParent
from id_cards.models import IDCard
from onboarding import registry
from tests.bugfix.acad_people_helpers import make_parent, make_section, make_student, make_year
from .helpers import BASE, CLASS_COLS, YEAR_COLS, csv_upload, workbook
from django.core.files.uploadedfile import SimpleUploadedFile


@pytest.fixture(autouse=True)
def _fast_hasher(settings):
    settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']


@pytest.fixture
def admin(org_a, make_client):
    return make_client(org_a, 'school_admin')


def cols(key):
    return [c.name for c in registry.get(key).columns]


def srow(**kw):
    d = dict(first_name='Asha', last_name='Verma', admission_number='A001', date_of_birth='2015-03-04', gender='female',
             grade='5', section='A', father_name='Ram Verma', parent_phone='9876543210', parent_email='ram@example.com',
             address='1 Road', blood_group='O+', admission_date='2024-04-01')
    d.update(kw)
    return [d.get(c, '') for c in cols('students')]


def prow(**kw):
    d = dict(admission_number='A001', parent_name='Sita Verma', relationship='mother', phone='9123456780')
    d.update(kw)
    return [d.get(c, '') for c in cols('parents')]


def sheets(students=None, parents=None, **others):
    out = {}
    if students is not None:
        out['Students'] = (cols('students'), students)
    if parents is not None:
        out['Parents'] = (cols('parents'), parents)
    out.update(others)
    return out


def upload(client, sh, name='setup.xlsx'):
    r = client.post(BASE + 'runs/', {'file': SimpleUploadedFile(name, workbook(sh))}, format='multipart')
    assert r.status_code == 201, r.data
    return r


def commit(client, run_id, **extra):
    """-> (last response, concatenated credentials csv text)"""
    creds, last = '', None
    for _ in range(50):
        last = client.post(f'{BASE}runs/{run_id}/commit/', {'limit': 2, **extra}, format='json')
        assert last.status_code == 200, last.data
        creds += (last.data.get('extras') or {}).get('credentials', {}).get('csv', '')
        if last.data['done']:
            return last, creds
    raise AssertionError('never finished')


def cred_rows(text):
    return list(csv.DictReader(io.StringIO(text)))


@pytest.fixture
def section(org_a):
    return make_section(org_a, year=make_year(org_a), number=5, name='A')


def issues(r):
    return {(i['sheet'], i['row']): i for i in r.data['issues']}


# ------------------------------------------------------------------ students
def test_students_validate_only_writes_nothing(admin, org_a, section):
    r = upload(admin, sheets([srow(), srow(first_name='Bela', admission_number='A002', father_name='', parent_phone='')]))
    d = r.data['datasets']['students']
    assert d['create'] == 2 and d['errors'] == 0
    assert not Student.all_objects.filter(organization=org_a).exists()
    assert not Parent.all_objects.filter(organization=org_a).exists()


def test_students_commit_matches_student_import_behaviour(admin, org_a, section):
    r = upload(admin, sheets([srow(), srow(first_name='Bela', admission_number='A002', roll_number='7',
                                          father_name='', parent_phone='', parent_email='')]))
    assert r.data['datasets']['students']['errors'] == 0   # no parent info at all is only a warning
    last, creds = commit(admin, r.data['id'])
    s = Student.all_objects.get(organization=org_a, admission_number='A001')
    assert s.current_section_id == section.id and s.academic_year_id == section.academic_year_id
    assert s.blood_group == 'O+' and s.user_profile.role == 'student'
    assert StudentEnrollment.objects.filter(student=s, section=section, is_current=True).count() == 1
    assert IDCard.all_objects.filter(student=s).exists()
    link = StudentParent.objects.get(student=s)
    assert link.parent.phone == '9876543210' and link.is_primary
    assert link.parent.user_profile.role == 'parent'
    rows = cred_rows(creds)
    assert len(rows) == 2 and rows[0]['admission_number'] == 'A001' and rows[1]['parent_account'] == 'none'
    assert rows[0]['student_password'] and rows[0]['parent_password'] and rows[0]['parent_account'] == 'new'
    assert User.objects.get(username=rows[0]['parent_username']).check_password(rows[0]['parent_password'])
    assert Student.all_objects.get(admission_number='A002').roll_number == '7'
    assert not StudentParent.objects.filter(student__admission_number='A002').exists()
    # passwords are never stored with the run
    run = admin.get(f'{BASE}runs/{r.data["id"]}/').data
    assert rows[0]['parent_password'] not in str(run)


def test_students_reupload_is_unchanged_and_update_changes(admin, org_a, section):
    sh = sheets([srow()])
    commit(admin, upload(admin, sh).data['id'])
    r2 = upload(admin, sh)
    assert r2.data['datasets']['students']['unchanged'] == 1 and r2.data['datasets']['students']['create'] == 0
    last, creds = commit(admin, r2.data['id'])
    assert creds.count('\n') == 1 and last.data['commit']['summary']['students']['unchanged'] == 1   # header only
    assert Student.all_objects.filter(organization=org_a).count() == 1 and Parent.all_objects.filter(organization=org_a).count() == 1
    r3 = upload(admin, sheets([srow(first_name='Asha Rani', address='')]))
    assert r3.data['datasets']['students']['update'] == 1
    commit(admin, r3.data['id'])
    s = Student.all_objects.get(admission_number='A001')
    assert s.first_name == 'Asha Rani' and s.address_line1 == '1 Road'          # blank cell keeps the value
    assert IDCard.all_objects.filter(student=s).count() == 1


def test_students_bad_row_does_not_block(admin, org_a, section):
    sh = sheets([srow(admission_number='A010', grade='99'), srow(admission_number='A011', gender='robot'),
                 srow(admission_number='A012', first_name='Ok', father_name='Raj', parent_phone='9000000001', parent_email='')])
    r = upload(admin, sh)
    assert r.data['datasets']['students']['errors'] == 2
    bad = issues(r)
    assert 'Class "99" was not found' in bad[('students', 2)]['errors'][0]['message'] or \
        'Grade "99"' in bad[('students', 2)]['errors'][0]['message']
    assert admin.post(f'{BASE}runs/{r.data["id"]}/commit/', {}, format='json').status_code == 409
    last, _ = commit(admin, r.data['id'], valid_only=True)
    assert list(Student.all_objects.filter(organization=org_a).values_list('admission_number', flat=True)) == ['A012']


def test_students_template_example_row_is_ignored(admin, section):
    from onboarding import templates
    ds = registry.get('students')
    example = [ds.example_row()[c] for c in cols('students')]
    r = upload(admin, sheets([example, srow()]))
    assert r.data['datasets']['students']['example_ignored'] == 1 and r.data['datasets']['students']['total'] == 1


def test_students_tenant_isolation(admin, org_a, org_b, section):
    other = make_section(org_b, year=make_year(org_b), number=7, name='Z')
    foreign = make_student(org_b, other, adm='A001')
    foreign_parent = make_parent(org_b, phone='9876543210')
    r = upload(admin, sheets([srow(admission_number='B1', grade='7', section='Z'), srow(admission_number='A001')]))
    d = issues(r)
    assert ('students', 2) in d and 'not found' in d[('students', 2)]['errors'][0]['message']   # org B class invisible
    last, _ = commit(admin, r.data['id'], valid_only=True)
    mine = Student.all_objects.get(organization=org_a, admission_number='A001')
    assert mine.id != foreign.id and Student.all_objects.get(pk=foreign.pk).first_name == foreign.first_name
    assert registry.get('students').existing_count(org_a) == 1 and registry.get('students').existing_count(org_b) == 1
    assert not StudentParent.objects.filter(student=mine, parent=foreign_parent).exists()
    assert Parent.all_objects.filter(organization=org_a).count() == 1 and StudentParent.objects.filter(student=mine).count() == 1


def test_students_duplicate_warning_not_error(admin, org_a, section):
    old = make_student(org_a, section, adm='OLD1')
    Student.all_objects.filter(pk=old.pk).update(first_name='Asha', last_name='Verma', date_of_birth='2015-03-04')
    r = upload(admin, sheets([srow(admission_number='NEW1')]))
    i = issues(r)[('students', 2)]
    assert not i['errors'] and any('Possible duplicate' in w['message'] for w in i['warnings'])
    commit(admin, r.data['id'])
    assert Student.all_objects.filter(organization=org_a).count() == 2        # warning only, still imported


def test_students_float_case_and_leading_zero_admission_numbers(admin, org_a, section):
    make_student(org_a, section, adm='1001')
    make_student(org_a, section, adm='007')
    csv_text = (','.join(cols('students')) + '\n' +
                ','.join(['Asha', 'V', '1001.0', '2015-03-04', 'f', '', '5', 'A', '', '', '', '', '', '', '', '', '']) + '\n' +
                ','.join(['Jas', 'V', '007', '2015-03-04', 'f', '', '5', 'A', '', '', '', '', '', '', '', '', '']) + '\n' +
                ','.join(['Neo', 'V', 'a001', '2015-03-04', 'f', '', '5', 'A', '', '', '', '', '', '', '', '', '']) + '\n')
    r = admin.post(BASE + 'runs/', {'file': csv_upload(csv_text), 'dataset': 'students'}, format='multipart')
    assert r.status_code == 201, r.data
    assert r.data['datasets']['students']['update'] == 2 and r.data['datasets']['students']['create'] == 1
    commit(admin, r.data['id'])
    assert Student.all_objects.get(organization=org_a, admission_number='1001').first_name == 'Asha'
    assert Student.all_objects.get(organization=org_a, admission_number='007').first_name == 'Jas'
    assert Student.all_objects.filter(organization=org_a).count() == 3


def test_students_shared_parent_phone_makes_one_login(admin, org_a, section):
    r = upload(admin, sheets([srow(), srow(first_name='Beni', admission_number='A002')]))
    last, creds = commit(admin, r.data['id'])
    assert Parent.all_objects.filter(organization=org_a).count() == 1
    assert StudentParent.objects.count() == 2
    assert len(cred_rows(creds)) == 2


def test_students_existing_parent_by_phone_is_reused(admin, org_a, section):
    p = make_parent(org_a, phone='9876543210')
    upload_r = upload(admin, sheets([srow()]))
    commit(admin, upload_r.data['id'])
    assert Parent.all_objects.filter(organization=org_a).count() == 1
    assert StudentParent.objects.get().parent_id == p.id


def test_students_student_import_view_still_matches(admin, org_a, section):
    """The refactored validate_rows / create_parent keep the classic path working."""
    raw = dict(zip(si.ALL_COLUMNS, ['A', 'B', 'X1', '2015-01-01', 'male', '5', 'A', '', 'Dad B', '', '', '9999999999',
                                    '', '', '', '']))
    results, summary = si.validate_rows(org_a, [(2, raw)])
    assert summary['valid'] == 1 and results[0].section.id == section.id


# ------------------------------------------------------------------ cross-sheet resolution
def test_students_resolve_class_from_same_workbook(admin, org_a):
    sh = sheets([srow(), srow(admission_number='A002', first_name='Chai', grade='Class 6', section='B')],
                **{'Academic Years': (YEAR_COLS, [['2025-26', '2025-04-01', '2026-03-31', 'Yes', 'active']]),
                   'Classes and Sections': (CLASS_COLS, [['2025-26', 'Class 5', '', 'A', '', '', ''],
                                                         ['2025-26', 'Class 6', '', 'B', '', '', '']])})
    r = upload(admin, sh)
    assert r.data['totals']['errors'] == 0, r.data['issues']
    assert r.data['order'].index('classes_sections') < r.data['order'].index('students')
    commit(admin, r.data['id'])
    a = Student.all_objects.get(admission_number='A001')
    b = Student.all_objects.get(admission_number='A002')
    assert (a.current_section.grade.name, a.current_section.name, a.academic_year.name) == ('Class 5', 'A', '2025-26')
    assert (b.current_section.grade.name, b.current_section.name) == ('Class 6', 'B')


def test_students_unknown_class_or_year_is_an_error(admin, org_a, section):
    r = upload(admin, sheets([srow(academic_year='2099-00'), srow(admission_number='A2', section='Q')]))
    i = issues(r)
    assert i[('students', 2)]['errors'][0]['column'] == 'academic_year'
    assert i[('students', 3)]['errors'][0]['column'] == 'section'


def test_students_explicit_year_picks_that_years_section(admin, org_a, section):
    nxt = make_year(org_a, name='2026-27', current=False)
    nxt_section = make_section(org_a, year=nxt, number=5, name='A')
    r = upload(admin, sheets([srow(academic_year='2026-27'), srow(admission_number='A2')]))
    commit(admin, r.data['id'])
    assert Student.all_objects.get(admission_number='A001').current_section_id == nxt_section.id
    assert Student.all_objects.get(admission_number='A2').current_section_id == section.id   # current year by default


# ------------------------------------------------------------------ parents
def test_parents_add_link_flags_and_credentials(admin, org_a, section):
    s = make_student(org_a, section, adm='A001')
    r = upload(admin, sheets(parents=[prow(is_primary='Yes', can_pickup='Yes', is_emergency_contact='Yes',
                                           has_custody='No', priority='2', occupation='Teacher', relationship='other')]))
    assert r.data['datasets']['parents']['create'] == 1
    last, creds = commit(admin, r.data['id'])
    link = StudentParent.objects.get(student=s)
    assert link.is_primary and link.can_pickup and link.is_emergency_contact and not link.has_custody and link.priority == 2
    assert link.portal_access is True and link.parent.relation == 'guardian' and link.parent.occupation == 'Teacher'
    row = cred_rows(creds)[0]
    assert row['parent_phone'] == '9123456780' and row['parent_account'] == 'new' and row['parent_password']
    assert User.objects.get(username=row['parent_username']).profile.role == 'parent'


def test_parents_update_unchanged_and_primary_swap(admin, org_a, section):
    s = make_student(org_a, section, adm='A001')
    sh = sheets(parents=[prow(can_pickup='Yes')])
    commit(admin, upload(admin, sh).data['id'])
    again = upload(admin, sh)
    assert again.data['datasets']['parents']['unchanged'] == 1
    commit(admin, again.data['id'])
    assert StudentParent.objects.count() == 1 and Parent.all_objects.filter(organization=org_a).count() == 1
    upd = upload(admin, sheets(parents=[prow(can_pickup='No', is_primary='Yes'),
                                        prow(parent_name='Second', phone='9123456781', is_primary='Yes')]))
    assert upd.data['datasets']['parents']['update'] == 1 and upd.data['datasets']['parents']['create'] == 1
    commit(admin, upd.data['id'])
    links = {l.parent.phone: l for l in StudentParent.objects.filter(student=s)}
    assert links['9123456780'].can_pickup is False and links['9123456781'].is_primary
    assert links['9123456780'].is_primary is False        # one primary per student, last row wins
    assert StudentParent.objects.filter(student=s).count() == 2          # nothing deleted


def test_parents_reuse_existing_parent_by_phone_or_email(admin, org_a, section):
    s1 = make_student(org_a, section, adm='A001')
    s2 = make_student(org_a, section, adm='A002')
    commit(admin, upload(admin, sheets(parents=[prow()])).data['id'])
    r = upload(admin, sheets(parents=[prow(admission_number='A002', parent_name='Different Name', phone='', email='')]))
    assert 'Give a phone number or an email' in issues(r)[('parents', 2)]['errors'][0]['message']
    r = upload(admin, sheets(parents=[prow(admission_number='A002', parent_name='Different Name', phone='+91 91234 56780')]))
    commit(admin, r.data['id'])
    assert Parent.all_objects.filter(organization=org_a).count() == 1
    assert StudentParent.objects.filter(parent__phone='9123456780').count() == 2


def test_parents_errors_bad_row_does_not_block_and_tenant_isolation(admin, org_a, org_b, section):
    make_student(org_a, section, adm='A001')
    foreign = make_student(org_b, make_section(org_b, year=make_year(org_b), number=3), adm='F001')
    r = upload(admin, sheets(parents=[prow(admission_number='NOPE'), prow(admission_number='F001'),
                                      prow(phone='12'), prow(phone='', email='x@y.com', parent_name='Mail Only'),
                                      prow(parent_name='Fine', phone='9111111111')]))
    i = issues(r)
    assert 'was not found' in i[('parents', 2)]['errors'][0]['message']
    assert 'was not found' in i[('parents', 3)]['errors'][0]['message']       # other school's student
    assert i[('parents', 4)]['errors'][0]['column'] == 'phone'
    assert 'phone number is required' in i[('parents', 5)]['errors'][0]['message']   # can't make a login from e-mail only
    last, _ = commit(admin, r.data['id'], valid_only=True)
    assert StudentParent.objects.count() == 1
    assert not StudentParent.objects.filter(student=foreign).exists()


def test_parents_resolve_student_from_same_workbook_and_duplicate_rows(admin, org_a, section):
    r = upload(admin, sheets([srow()], [prow(), prow(parent_name='Again')]))
    i = issues(r)
    assert ('parents', 2) not in i and 'Duplicate of row 2' in i[('parents', 3)]['errors'][0]['message']
    assert r.data['order'].index('students') < r.data['order'].index('parents')


def test_parent_reuses_parent_created_by_students_sheet(admin, org_a, section):
    r = upload(admin, sheets([srow()], [prow(parent_name='Ram V', phone='9876543210', relationship='father',
                                             occupation='Farmer', can_pickup='yes')]))
    assert r.data['totals']['errors'] == 0, r.data['issues']
    commit(admin, r.data['id'])
    assert Parent.all_objects.filter(organization=org_a).count() == 1
    p = Parent.all_objects.get(organization=org_a)
    assert p.occupation == 'Farmer' and StudentParent.objects.get().can_pickup is True


# ------------------------------------------------------------------ end to end
def test_end_to_end_workbook(admin, org_a):
    sh = sheets(
        [srow(), srow(admission_number='1002.0', first_name='Bela', father_name='Ram Verma'),
         srow(admission_number='A003', first_name='Chet', grade='Class 6', section='B', father_name='Om Rao',
              parent_phone='9000011111', parent_email='')],
        [prow(), prow(admission_number='A003', parent_name='Uma Rao', relationship='mother', phone='9000022222',
                      is_emergency_contact='Yes', priority='1'),
         prow(admission_number='1002', parent_name='Grand Pa', relationship='other', phone='9000033333', can_pickup='Yes')],
        **{'Academic Years': (YEAR_COLS, [['2025-26', '2025-04-01', '2026-03-31', 'Yes', 'active']]),
           'Classes and Sections': (CLASS_COLS, [['2025-26', 'Class 5', '', 'A', '', '', ''],
                                                 ['2025-26', 'Class 6', '', 'B', '', '', '']])})
    r = upload(admin, sh)
    assert r.data['totals']['errors'] == 0, r.data['issues']
    assert r.data['order'] == ['academic_year', 'classes_sections', 'students', 'parents']
    last, creds = commit(admin, r.data['id'])
    students = {s.admission_number: s for s in Student.all_objects.filter(organization=org_a)}
    assert set(students) == {'A001', '1002', 'A003'}
    assert students['A003'].current_section.grade.name == 'Class 6' and students['A001'].current_section.name == 'A'
    assert all(IDCard.all_objects.filter(student=s).exists() for s in students.values())
    assert all(StudentEnrollment.objects.filter(student=s, is_current=True).count() == 1 for s in students.values())
    # Ram Verma's phone is shared by A001 and 1002: one parent; plus Om Rao, Sita, Uma, Grand Pa
    assert Parent.all_objects.filter(organization=org_a).count() == 5
    assert StudentParent.objects.filter(student=students['A001']).count() == 2
    assert StudentParent.objects.filter(student=students['A003']).count() == 2
    assert StudentParent.objects.filter(student=students['1002']).count() == 2
    assert StudentParent.objects.filter(parent__phone='9000022222').get().priority == 1
    rows = cred_rows(creds)
    assert len(rows) == 6      # 3 students + 3 new parents added by the Parents sheet
    assert {r_['parent_account'] for r_ in rows} <= {'new', 'existing (password unchanged)'}
    assert all(r_['parent_password'] for r_ in rows if r_['parent_account'] == 'new')
    assert last.data['commit']['summary']['students']['created'] == 3
    counts = (Student.all_objects.count(), Parent.all_objects.count(), StudentParent.objects.count(),
              IDCard.all_objects.count(), User.objects.count())
    # re-upload: everything unchanged, nothing duplicated, no new logins
    r2 = upload(admin, sh)
    for key in ('students', 'parents', 'classes_sections', 'academic_year'):
        d = r2.data['datasets'][key]
        assert d['unchanged'] == d['total'] and d['create'] == 0 and d['update'] == 0, (key, d)
    last2, creds2 = commit(admin, r2.data['id'])
    assert (Student.all_objects.count(), Parent.all_objects.count(), StudentParent.objects.count(),
            IDCard.all_objects.count(), User.objects.count()) == counts
    assert len(cred_rows(creds2)) == 0
