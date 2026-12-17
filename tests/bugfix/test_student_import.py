"""Bulk student/parent import (Excel/CSV): template, preview, commit."""
import csv
import io
import zipfile
from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook, load_workbook

from academics import student_import as si
from academics.models import Parent, Student, StudentEnrollment, StudentParent
from academics.models_student_import import StudentImportJob
from id_cards.models import IDCard
from .acad_people_helpers import make_parent, make_section, make_year, make_student

BASE = '/academics/student-imports/'


@pytest.fixture(autouse=True)
def _fast_hasher(settings):
    settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']

COLS = si.ALL_COLUMNS


def row(**kw):
    d = dict(first_name='Asha', last_name='Verma', admission_number='A001', date_of_birth='2015-03-04',
             gender='female', grade='5', section='A', roll_number='', father_name='Ram Verma', mother_name='',
             guardian_name='', parent_phone='9876543210', parent_email='ram@example.com', address='1 Road',
             blood_group='O+', admission_date='2024-04-01')
    d.update(kw)
    return d


def csv_file(rows, name='students.csv', cols=COLS):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in rows:
        w.writerow([r.get(c, '') for c in cols])
    return SimpleUploadedFile(name, buf.getvalue().encode(), content_type='text/csv')


def xlsx_file(rows, name='students.xlsx'):
    wb = Workbook()
    ws = wb.active
    ws.append(COLS)
    for r in rows:
        ws.append([r.get(c, '') for c in COLS])
    out = io.BytesIO()
    wb.save(out)
    return SimpleUploadedFile(name, out.getvalue())


@pytest.fixture
def setup(org_a, make_client):
    year = make_year(org_a)
    section = make_section(org_a, year=year, number=5, name='A')
    return make_client(org_a, 'school_admin'), section, org_a


def preview(c, rows, **extra):
    return c.post(BASE + 'preview/', {'file': csv_file(rows), **extra}, format='multipart')


def commit(c, token, **extra):
    return c.post(BASE + 'commit/', {'token': token, **extra}, format='multipart')


def errs(resp, i=0):
    return {e['field'] for e in resp.data['rows'][i]['errors']}


# ------------------------------------------------------------------ template
def test_template_xlsx_and_csv(setup):
    c, _, _ = setup
    r = c.get(BASE + 'template/?format=xlsx')
    assert r.status_code == 200 and 'attachment' in r['Content-Disposition']
    ws = load_workbook(io.BytesIO(r.content)).worksheets[0]
    assert [x.value for x in ws[1]] == COLS
    assert ws.max_row == 2
    r = c.get(BASE + 'template/?format=csv')
    text = r.content.decode('utf-8-sig')
    assert text.splitlines()[0].split(',') == COLS and len(text.strip().splitlines()) == 2
    assert c.get(BASE + 'template/?format=pdf').status_code == 400


def test_untouched_template_example_is_ignored(setup):
    c, _, _ = setup
    r = c.post(BASE + 'preview/', {'file': SimpleUploadedFile('t.csv', c.get(BASE + 'template/?format=csv').content)}, format='multipart')
    assert r.status_code == 200
    assert r.data['rows'][0]['action'] == 'skip' and r.data['summary']['valid'] == 0


# ------------------------------------------------------------------ preview validation
def test_preview_valid_row_writes_nothing(setup):
    c, _, org = setup
    r = preview(c, [row()])
    assert r.status_code == 200, r.content
    assert r.data['summary']['total'] == 1 and r.data['summary']['valid'] == 1
    assert r.data['summary']['new_parents'] == 1 and r.data['token']
    assert not Student.all_objects.filter(organization=org).exists()
    assert not User.objects.filter(username__startswith='student_').exists()
    assert StudentImportJob.all_objects.filter(organization=org, status='previewed').count() == 1


def test_preview_xlsx_with_dates_and_numbers(setup):
    import datetime
    c, _, _ = setup
    wb = Workbook()
    ws = wb.active
    ws.append(COLS)
    r0 = row(admission_number=2024001, date_of_birth=datetime.datetime(2015, 3, 4), parent_phone=9876543210)
    ws.append([r0.get(k, '') for k in COLS])
    out = io.BytesIO(); wb.save(out)
    r = c.post(BASE + 'preview/', {'file': SimpleUploadedFile('s.xlsx', out.getvalue())}, format='multipart')
    assert r.status_code == 200, r.content
    assert r.data['rows'][0]['errors'] == [] and r.data['rows'][0]['data']['admission_number'] == '2024001'


@pytest.mark.parametrize('kw,field', [
    (dict(first_name=''), 'first_name'),
    (dict(date_of_birth='31/02/2015'), 'date_of_birth'),
    (dict(date_of_birth='2999-01-01'), 'date_of_birth'),
    (dict(gender='robot'), 'gender'),
    (dict(grade='99'), 'grade'),
    (dict(section='Z'), 'section'),
    (dict(parent_phone='12345'), 'parent_phone'),
    (dict(parent_email='not-an-email'), 'parent_email'),
    (dict(admission_date='soon'), 'admission_date'),
    (dict(father_name='Ram Verma', parent_phone=''), 'parent_phone'),
])
def test_preview_row_errors(setup, kw, field):
    c, _, _ = setup
    r = preview(c, [row(**kw)])
    assert r.status_code == 200
    assert field in errs(r) and r.data['summary']['errors'] == 1 and r.data['summary']['valid'] == 0


def test_grade_and_section_match_case_insensitively(setup):
    c, section, _ = setup
    for grade in ('Class 5', 'grade 5', '5', section.grade.name.upper()):
        r = preview(c, [row(grade=grade, section='a')])
        assert r.data['rows'][0]['errors'] == [], grade


def test_other_school_sections_are_unknown(org_a, org_b, make_client):
    make_section(org_b, number=7, name='A')
    c = make_client(org_a, 'school_admin')
    make_section(org_a, number=5, name='A')
    r = preview(c, [row(grade='7')])
    assert 'grade' in errs(r)


def test_duplicate_admission_in_file_and_in_db(setup):
    c, section, org = setup
    make_student(org, section=section, adm='DB1')
    r = preview(c, [row(admission_number='N1'), row(admission_number='n1', first_name='Dup'), row(admission_number='db1')])
    assert r.data['rows'][0]['errors'] == []
    assert 'admission_number' in errs(r, 1)
    third = r.data['rows'][2]
    assert third['action'] == 'skip' and third['status'] == 'skip' and not third['errors']
    assert r.data['summary']['skipped'] == 1


def test_warnings_blood_group_and_no_parent(setup):
    c, _, _ = setup
    r = preview(c, [row(blood_group='Z9', father_name='', parent_phone='', parent_email='')])
    assert r.data['rows'][0]['status'] == 'warning'
    assert r.data['summary']['warnings'] == 1 and r.data['summary']['valid'] == 1


def test_sibling_parent_sharing_and_existing_parent(setup):
    c, section, org = setup
    existing = make_parent(org, phone='9111111111', email='old@example.com')
    r = preview(c, [row(admission_number='S1'), row(admission_number='S2', first_name='Bro', parent_phone='+91 98765-43210'),
                    row(admission_number='S3', parent_phone='9111111111', father_name='Other')])
    s = r.data['summary']
    assert s['new_parents'] == 1 and s['existing_parents'] == 1 and s['valid'] == 3
    assert r.data['rows'][1]['parent']['shared_in_file'] is True
    assert r.data['rows'][2]['parent']['parent_id'] == str(existing.id)


# ------------------------------------------------------------------ commit
def test_commit_creates_everything_and_credentials_once(setup):
    c, section, org = setup
    r = preview(c, [row(admission_number='C1', roll_number='7'),
                    row(admission_number='C2', first_name='Bro', parent_phone='9876543210')])
    assert 'credentials_csv' not in r.data and 'password' not in str(r.data).lower()
    token = r.data['token']
    r = commit(c, token)
    assert r.status_code == 200, r.content
    s = r.data['summary']
    assert s['created'] == 2 and s['failed'] == 0 and s['parents_created'] == 1 and s['parents_linked'] == 2
    stu = Student.all_objects.get(organization=org, admission_number='C1')
    assert stu.current_section_id == section.id and stu.user_profile.role == 'student'
    assert stu.user_profile.must_change_password
    enr = StudentEnrollment.objects.get(student=stu)
    assert enr.is_current and enr.section_id == section.id and enr.roll_number == '7'
    assert Parent.all_objects.filter(organization=org).count() == 1
    parent = Parent.all_objects.get(organization=org)
    assert StudentParent.objects.filter(parent=parent).count() == 2
    assert parent.user_profile.role == 'parent'
    # credentials sheet: usable passwords
    rows = list(csv.DictReader(io.StringIO(r.data['credentials_csv'])))
    assert len(rows) == 2 and r.data['credentials_filename'].endswith('.csv')
    pw = next(x['parent_password'] for x in rows if x['parent_account'] == 'new')
    assert User.objects.get(username=parent.user_profile.user.username).check_password(pw)
    spw = rows[0]['student_password']
    assert User.objects.get(username=rows[0]['student_username']).check_password(spw)
    # job audit, upload dropped, second commit refused
    job = StudentImportJob.all_objects.get(pk=r.data['job_id'])
    assert job.status == 'completed' and job.created_count == 2 and not job.file_data
    assert commit(c, token).status_code == 409
    listing = c.get(BASE).data
    assert listing['count'] >= 1 and 'password' not in str(listing).lower()


def test_id_cards_auto_issued_for_imported_students(setup):
    c, _, org = setup
    t = preview(c, [row(admission_number='K1'), row(admission_number='K2', parent_phone='9000000001')]).data['token']
    assert commit(c, t).status_code == 200
    for adm in ('K1', 'K2'):
        card = IDCard.all_objects.get(student__admission_number=adm)
        assert card.status == 'ready_to_print' and card.organization_id == org.id


def test_atomic_per_row_failure(setup):
    c, _, org = setup
    t = preview(c, [row(admission_number='G1'), row(admission_number='BAD', parent_phone='9000000002'),
                    row(admission_number='G2', parent_phone='9000000003')]).data['token']
    real = StudentParent.objects.create

    def boom(*a, **kw):
        if kw['student'].admission_number == 'BAD':
            raise RuntimeError('db exploded')
        return real(*a, **kw)

    with mock.patch.object(StudentParent.objects, 'create', side_effect=boom):
        r = commit(c, t)
    assert r.status_code == 200
    st = {x['admission_number']: x['status'] for x in r.data['rows']}
    assert st == {'G1': 'created', 'BAD': 'failed', 'G2': 'created'}
    assert 'exploded' not in str(r.data)
    assert not Student.all_objects.filter(admission_number='BAD').exists()
    assert not User.objects.filter(username__in=['student_bad', 'parent_9000000002']).exists()
    assert not StudentEnrollment.objects.filter(student__admission_number='BAD').exists()
    assert not IDCard.all_objects.filter(student__admission_number='BAD').exists()
    assert Student.all_objects.filter(admission_number__in=['G1', 'G2']).count() == 2
    assert r.data['summary']['failed'] == 1 and r.data['summary']['created'] == 2


def test_invalid_rows_reported_failed_good_rows_still_created(setup):
    c, _, org = setup
    t = preview(c, [row(admission_number='V1'), row(admission_number='V2', gender='x')]).data['token']
    r = commit(c, t)
    assert [x['status'] for x in r.data['rows']] == ['created', 'failed']
    assert Student.all_objects.filter(organization=org).count() == 1


def test_reupload_skips_existing_and_update_flag_updates(setup):
    c, section, org = setup
    t = preview(c, [row(admission_number='R1')]).data['token']
    commit(c, t)
    n_users = User.objects.count()
    t2 = preview(c, [row(admission_number='R1', first_name='Changed')]).data['token']
    r = commit(c, t2)
    assert r.data['rows'][0]['status'] == 'skipped' and r.data['summary']['created'] == 0
    assert Student.all_objects.get(admission_number='R1').first_name == 'Asha'
    assert User.objects.count() == n_users
    assert r.data['credentials_csv'].strip() == ','.join(si.CREDENTIAL_HEADERS)  # header only: no logins
    sec2 = make_section(org, year=section.academic_year, number=6, name='B')
    t3 = preview(c, [row(admission_number='R1', first_name='Changed', grade='6', section='B')], update_existing='true').data['token']
    r = commit(c, t3)
    assert r.data['rows'][0]['status'] == 'updated'
    s = Student.all_objects.get(admission_number='R1')
    assert s.first_name == 'Changed' and s.current_section_id == sec2.id
    assert StudentEnrollment.objects.get(student=s, is_current=True).section_id == sec2.id
    assert Parent.all_objects.filter(organization=org).count() == 1


def test_dry_run_writes_nothing_and_keeps_token_usable(setup):
    c, _, org = setup
    t = preview(c, [row(admission_number='D1')]).data['token']
    r = commit(c, t, dry_run='true')
    assert r.data['dry_run'] and r.data['rows'][0]['status'] == 'would_create' and r.data['credentials_csv'] is None
    assert not Student.all_objects.filter(organization=org).exists()
    assert commit(c, t).data['summary']['created'] == 1


def test_commit_with_resent_file(setup):
    c, _, org = setup
    r = c.post(BASE + 'commit/', {'file': csv_file([row(admission_number='F1')])}, format='multipart')
    assert r.status_code == 200 and r.data['summary']['created'] == 1 and r.data['credentials_csv']
    r = c.post(BASE + 'commit/', {'file': xlsx_file([row(admission_number='F2', parent_phone='9000000009')])}, format='multipart')
    assert r.data['summary']['created'] == 1


# ------------------------------------------------------------------ security
@pytest.mark.parametrize('role', ['school_staff', 'parent', 'student'])
def test_non_admin_forbidden(org_a, make_client, role):
    c = make_client(org_a, role)
    assert c.get(BASE).status_code == 403
    assert c.get(BASE + 'template/').status_code == 403
    assert c.post(BASE + 'preview/', {'file': csv_file([row()])}, format='multipart').status_code == 403
    assert c.post(BASE + 'commit/', {'token': 'x'}, format='multipart').status_code == 403


def test_anonymous_rejected(anon_client):
    assert anon_client.get(BASE).status_code in (401, 403)


def test_cross_school_isolation(org_a, org_b, make_client):
    section_b = make_section(org_b, number=5, name='A')
    ca = make_client(org_a, 'school_admin')
    cb = make_client(org_b, 'school_admin')
    make_section(org_a, number=5, name='A')
    t = preview(ca, [row(admission_number='X1')]).data['token']
    # B cannot use A's token, nor see A's jobs
    assert commit(cb, t).status_code == 400
    assert cb.get(BASE).data['count'] == 0 and ca.get(BASE).data['count'] == 1
    # a logged-in-to-A admin asking for B's data gets nothing of B's
    sneaky = make_client(org_a, 'school_admin', header_org=org_b)
    assert sneaky.get(BASE).status_code == 403
    # same admission number in two schools is fine
    commit(ca, t)
    t_b = preview(cb, [row(admission_number='X1', parent_phone='9876543210')]).data['token']
    assert commit(cb, t_b).data['summary']['created'] == 1
    assert Parent.all_objects.filter(organization=org_a).count() == 1 and Parent.all_objects.filter(organization=org_b).count() == 1
    assert Student.all_objects.get(organization=org_b, admission_number='X1').current_section_id == section_b.id


def test_parent_of_other_school_not_matched(org_a, org_b, make_client):
    make_parent(org_b, phone='9876543210')
    make_section(org_a, number=5, name='A')
    c = make_client(org_a, 'school_admin')
    assert preview(c, [row()]).data['rows'][0]['parent']['match'] == 'new'


def test_size_and_row_limits(setup, monkeypatch):
    c, _, _ = setup
    big = SimpleUploadedFile('big.csv', b'a' * (5 * 1024 * 1024 + 10))
    assert c.post(BASE + 'preview/', {'file': big}, format='multipart').status_code == 413
    rows = [row(admission_number=f'L{i}') for i in range(2001)]
    r = preview(c, rows)
    assert r.status_code == 400 and r.data['code'] == 'too_many_rows'
    assert preview(c, [row(admission_number=f'L{i}') for i in range(2000)]).status_code == 200


def test_bad_files(setup):
    c, _, _ = setup
    post = lambda f: c.post(BASE + 'preview/', {'file': f}, format='multipart')
    assert post(SimpleUploadedFile('a.txt', b'x')).status_code == 400
    assert post(SimpleUploadedFile('a.xls', b'x')).status_code == 400
    assert post(SimpleUploadedFile('a.xlsx', b'not a zip')).status_code == 400
    assert post(SimpleUploadedFile('a.xlsx', b'PK\x03\x04junk')).status_code == 400
    assert post(SimpleUploadedFile('a.csv', b'')).status_code == 400
    r = post(SimpleUploadedFile('a.csv', b'first_name,last_name\nA,B\n'))
    assert r.status_code == 400 and r.data['code'] == 'missing_columns' and 'admission_number' in r.data['error']
    assert c.post(BASE + 'preview/', {}, format='multipart').status_code == 400


def test_zip_bomb_rejected():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('xl/big.xml', b'0' * (30 * 1024 * 1024))
    with pytest.raises(si.ImportFileError):
        si.parse_upload('bomb.xlsx', buf.getvalue())


def test_formula_injection_stripped_in_sheets(setup):
    c, _, _ = setup
    assert si.safe_cell('=HYPERLINK("x")') == 'HYPERLINK("x")'
    assert si.safe_cell('@SUM(1)') == 'SUM(1)' and si.safe_cell('+1+1') == '1+1' and si.safe_cell('-2') == '2'
    t = preview(c, [row(admission_number='E1', first_name='=cmd', last_name='@evil', father_name='+Ram -Sharma')]).data['token']
    r = commit(c, t)
    assert r.data['summary']['created'] == 1
    for cell in next(csv.reader(io.StringIO(r.data['credentials_csv'])))[0:1]:
        pass
    for line in csv.reader(io.StringIO(r.data['credentials_csv'])):
        assert all(not v or v[0] not in '=+-@' for v in line)


# ------------------------------------------------------------------ chunked commit
def _bulk(n, start=0):
    return [row(admission_number=f'B{start + i:04d}', first_name=f'K{start + i}',
                father_name=f'Pa K{start + i}', parent_phone=f'9{start + i + 100000000:09d}',
                parent_email=f'p{start + i}@example.com') for i in range(n)]


def _run_chunks(c, token, limit):
    out, offset, csv_text, calls = [], 0, '', 0
    while True:
        r = commit(c, token, offset=offset, limit=limit)
        assert r.status_code == 200, r.content
        calls += 1
        out += r.data['rows']
        csv_text += r.data['credentials_csv'] or ''
        if r.data['done']:
            return r, out, csv_text, calls
        assert r.data['next_offset'] == offset + limit and r.data['offset'] == offset
        offset = r.data['next_offset']
        token = r.data['token'] or token


def test_chunked_commit_matches_single_pass(org_a, make_client):
    make_section(org_a, number=5, name='A')
    c = make_client(org_a, 'school_admin')
    rows = _bulk(120)
    rows[7]['gender'] = 'bad'                                     # one failing row
    rows[60]['admission_number'] = rows[59]['admission_number']   # duplicate in file (row fails)
    rows[100]['parent_phone'] = rows[99]['parent_phone']          # sibling across a chunk boundary? same chunk
    rows[55]['parent_phone'] = rows[10]['parent_phone']           # sibling across chunks

    t = preview(c, rows).data['token']
    r, out, csv_text, calls = _run_chunks(c, t, limit=50)
    assert calls == 3 and len(out) == 120 and r.data['done'] and r.data['total'] == 120
    s = r.data['summary_so_far']
    assert s['created'] == 118 and s['failed'] == 2 and s['processed'] == 120
    assert s['parents_created'] == 116 and s['parents_linked'] == 118
    assert Student.all_objects.filter(organization=org_a).count() == 118
    assert csv_text.count('\r\n') == 1 + 118 and csv_text.startswith('admission_number,')
    parsed = list(csv.DictReader(io.StringIO(csv_text)))
    assert len({p['student_username'] for p in parsed}) == 118
    job = StudentImportJob.all_objects.get(pk=r.data['job_id'])
    assert job.status == 'completed' and job.next_offset == 120 and not job.file_data
    assert commit(c, t).status_code == 409

    # the same file in one pass (fresh school) gives the same counts
    org2 = type(org_a).objects.create(name='S2', slug='s2', email='s2@example.com')
    make_section(org2, number=5, name='A')
    c2 = make_client(org2, 'school_admin')
    t2 = preview(c2, rows).data['token']
    r2 = commit(c2, t2, limit=100)
    assert r2.data['done'] is False
    r2 = commit(c2, r2.data['token'], offset=100, limit=100)
    assert r2.data['done']
    s2 = r2.data['summary_so_far']
    for k in ('created', 'failed', 'skipped', 'parents_created', 'parents_linked'):
        assert s2[k] == s[k], k


def test_chunk_retry_is_idempotent(setup):
    c, _, org = setup
    t = preview(c, _bulk(6)).data['token']
    r1 = commit(c, t, offset=0, limit=3)
    assert r1.data['summary_so_far']['created'] == 3 and r1.data['next_offset'] == 3 and not r1.data['done']
    again = commit(c, t, offset=0, limit=3)         # client never saw the response
    assert [x['status'] for x in again.data['rows']] == ['skipped'] * 3
    assert again.data['summary_so_far']['created'] == 3 and again.data['summary_so_far']['skipped'] == 0
    assert again.data['next_offset'] == 3 and not again.data['done']
    assert Student.all_objects.filter(organization=org).count() == 3
    r2 = commit(c, t, offset=3, limit=3)
    assert r2.data['done'] and r2.data['summary_so_far']['created'] == 6
    assert Student.all_objects.filter(organization=org).count() == 6
    assert 'admission_number' not in (r2.data['credentials_csv'] or '')  # header only on the first chunk


def test_crashed_chunk_retry_counts_existing_as_skipped(setup):
    c, _, org = setup
    t = preview(c, _bulk(4)).data['token']
    real = StudentParent.objects.create

    def boom(*a, **kw):
        if kw['student'].admission_number == 'B0002':
            raise KeyboardInterrupt  # not an Exception: simulates the process dying mid-chunk
        return real(*a, **kw)

    with mock.patch.object(StudentParent.objects, 'create', side_effect=boom):
        with pytest.raises(KeyboardInterrupt):
            commit(c, t, offset=0, limit=4)
    assert Student.all_objects.filter(organization=org).count() == 2
    job = StudentImportJob.all_objects.get(organization=org)
    assert job.next_offset == 0 and job.chunk_started_at is not None
    StudentImportJob.all_objects.filter(pk=job.pk).update(chunk_started_at=None)  # lock window elapsed
    r = commit(c, t, offset=0, limit=4)
    st = [x['status'] for x in r.data['rows']]
    assert st == ['skipped', 'skipped', 'created', 'created'] and r.data['done']
    assert Student.all_objects.filter(organization=org).count() == 4


def test_parallel_chunk_blocked_and_bad_offsets(setup):
    c, _, org = setup
    t = preview(c, _bulk(4)).data['token']
    assert commit(c, t, offset=2, limit=2).status_code == 400          # gap: nothing done yet
    job = StudentImportJob.all_objects.get(organization=org)
    from django.utils import timezone
    StudentImportJob.all_objects.filter(pk=job.pk).update(chunk_started_at=timezone.now())
    r = commit(c, t, offset=0, limit=2)
    assert r.status_code == 409 and r.data['code'] == 'chunk_in_progress'
    assert commit(c, t, limit='x').status_code == 400
    StudentImportJob.all_objects.filter(pk=job.pk).update(chunk_started_at=None)
    assert commit(c, t, offset=0, limit=1000).data['rows'].__len__() == 4  # limit capped at 100, file has 4


def test_limit_is_capped_at_100(setup):
    c, _, _ = setup
    t = preview(c, _bulk(120)).data['token']
    r = commit(c, t, limit=500)
    assert len(r.data['rows']) == 100 and r.data['next_offset'] == 100 and not r.data['done']


def test_stale_committing_job_resumes_from_saved_offset(setup):
    from datetime import timedelta
    from django.utils import timezone
    c, _, org = setup
    t = preview(c, _bulk(6)).data['token']
    assert commit(c, t, offset=0, limit=2).data['next_offset'] == 2
    job = StudentImportJob.all_objects.get(organization=org)
    assert job.status == 'committing' and job.next_offset == 2
    StudentImportJob.all_objects.filter(pk=job.pk).update(last_chunk_at=timezone.now() - timedelta(minutes=20))
    # client asks for offset 0 (or anything): the job resumes where it stopped
    r = commit(c, t, offset=0, limit=2)
    assert r.status_code == 200 and r.data['offset'] == 2 and r.data['next_offset'] == 4
    assert [x['admission_number'] for x in r.data['rows']] == ['B0002', 'B0003']
    assert Student.all_objects.filter(organization=org).count() == 4
    r = commit(c, t, offset=4, limit=2)
    assert r.data['done'] and Student.all_objects.filter(organization=org).count() == 6


def test_dry_run_ignores_chunking_and_resent_file_dry_run_leaves_no_upload(setup):
    c, _, org = setup
    r = c.post(BASE + 'commit/', {'file': csv_file(_bulk(5)), 'dry_run': 'true', 'limit': 2}, format='multipart')
    assert r.data['done'] and len(r.data['rows']) == 5 and not Student.all_objects.filter(organization=org).exists()
    job = StudentImportJob.all_objects.get(organization=org)
    assert job.status == 'dry_run' and not job.file_data


def test_resent_file_returns_token_to_continue(setup):
    c, _, org = setup
    r = c.post(BASE + 'commit/', {'file': csv_file(_bulk(5)), 'limit': 2}, format='multipart')
    assert not r.data['done'] and r.data['token'] and r.data['next_offset'] == 2
    r = commit(c, r.data['token'], offset=2, limit=10)
    assert r.data['done'] and Student.all_objects.filter(organization=org).count() == 5
