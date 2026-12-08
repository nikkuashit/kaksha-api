import io
import zipfile

import pytest
from openpyxl import load_workbook

from academics.student_import import ImportFileError
from onboarding import parsing
from .helpers import BASE, csv_upload, upload, workbook, xlsx_upload, YEAR_COLS


def test_full_workbook_template(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    r = c.get(BASE + 'template/')
    assert r.status_code == 200 and 'attachment' in r['Content-Disposition']
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames[0] == 'Instructions'
    for name in ('Academic Years', 'Classes and Sections', 'Subjects', 'Holidays', 'Lists'):
        assert name in wb.sheetnames
    assert wb['Lists'].sheet_state == 'hidden'
    ws = wb['Academic Years']
    assert ws['A1'].value == 'Academic year *' and ws['A1'].comment is not None
    assert ws['A2'].fill.fgColor.rgb.endswith('E7E6E6')
    assert ws.data_validations.dataValidation          # dropdowns (is_current / status)
    assert ws['B2'].number_format == 'yyyy-mm-dd'
    assert any('Nothing is deleted' in str(row[0].value) for row in wb['Instructions'].iter_rows())


def test_template_lists_include_db_values_of_this_school_only(org_a, org_b, make_client):
    from tests.bugfix.acad_people_helpers import make_year
    from academics.models import Grade
    ya, yb = make_year(org_a, 'A-YEAR'), make_year(org_b, 'B-YEAR')
    Grade.objects.create(number=5, name='Class Five A', academic_year=ya)
    Grade.objects.create(number=6, name='Class Six B', academic_year=yb)
    c = make_client(org_a, 'school_admin')
    wb = load_workbook(io.BytesIO(c.get(BASE + 'template/?datasets=classes_sections').content))
    values = {cell.value for row in wb['Lists'].iter_rows() for cell in row if cell.value}
    assert 'Class Five A' in values and 'A-YEAR' in values
    assert 'Class Six B' not in values and 'B-YEAR' not in values


def test_single_dataset_templates(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    x = c.get(BASE + 'datasets/subjects/template/?file_format=xlsx')
    assert load_workbook(io.BytesIO(x.content)).sheetnames == ['Instructions', 'Subjects', 'Lists']
    v = c.get(BASE + 'datasets/subjects/template/?file_format=csv')
    assert v.content.startswith(b'\xef\xbb\xbf') and b'Subject code *' in v.content
    assert c.get(BASE + 'datasets/nope/template/').status_code == 404
    assert c.get(BASE + 'datasets/subjects/template/?file_format=pdf').status_code == 400
    assert c.get(BASE + 'template/?datasets=zzz').status_code == 400


def test_template_roundtrip_example_row_ignored(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    content = c.get(BASE + 'template/').content
    from django.core.files.uploadedfile import SimpleUploadedFile
    r = c.post(BASE + 'runs/', {'file': SimpleUploadedFile('t.xlsx', content)}, format='multipart')
    assert r.status_code == 400 and r.data['code'] == 'no_rows'
    csv_t = c.get(BASE + 'datasets/subjects/template/?file_format=csv').content
    r = c.post(BASE + 'runs/', {'file': SimpleUploadedFile('t.csv', csv_t)}, format='multipart')
    assert r.status_code == 400 and r.data['code'] == 'no_rows'


# ------------------------------------------------------------------ parsing
def test_csv_bom_whitespace_and_detection(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    text = '﻿Subject code *,Subject name *\r\n  MATH  , Mathematics  \r\n'
    r = c.post(BASE + 'runs/', {'file': csv_upload(text)}, format='multipart')
    assert r.status_code == 201
    row = r.data['datasets']['subjects']
    assert row['create'] == 1 and row['errors'] == 0


def test_csv_explicit_dataset_and_unknown(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    text = 'code,name\nMATH,Maths\n'
    r = c.post(BASE + 'runs/', {'file': csv_upload(text), 'dataset': 'subjects'}, format='multipart')
    assert r.status_code == 201
    r = c.post(BASE + 'runs/', {'file': csv_upload(text), 'dataset': 'bogus'}, format='multipart')
    assert r.status_code == 400 and r.data['code'] == 'unknown_dataset'
    r = c.post(BASE + 'runs/', {'file': csv_upload('foo,bar\n1,2\n')}, format='multipart')
    assert r.status_code == 400


def test_float_looking_ints_and_bad_dates(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    sheets = {'Classes and Sections': (['Class', 'Class number', 'Section'], [['Special', 7.0, 'A']]),
              'Academic Years': (YEAR_COLS, [['2025-26', 'not a date', '2026-03-31', '', '']])}
    r = upload(c, sheets)
    issues = {(i['sheet'], i['row']): i for i in r.data['issues']}
    year_err = issues[('academic_year', 2)]['errors'][0]
    assert year_err['column'] == 'start_date' and 'YYYY-MM-DD' in year_err['message']
    class_issues = [i for i in r.data['issues'] if i['sheet'] == 'classes_sections']
    assert not any(e['column'] == 'grade_number' for i in class_issues for e in i['errors'])   # 7.0 -> 7


def test_excel_dates_and_unknown_columns_and_sheets(org_a, make_client):
    from datetime import date
    c = make_client(org_a, 'school_admin')
    sheets = {'Academic Years': (YEAR_COLS + ['Mystery'], [['2025-26', date(2025, 4, 1), date(2026, 3, 31), 'yes', 'Active', 'x']]),
              'Random': (['a'], [['b']])}
    r = upload(c, sheets)
    assert r.status_code == 201
    assert r.data['datasets']['academic_year']['create'] == 1
    assert r.data['ignored_columns']['academic_year'] == ['Mystery']
    assert any('Random' in w for w in r.data['warnings'])


def test_missing_required_column_is_sheet_error(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    r = upload(c, {'Subjects': (['Subject code *'], [['MATH']])})
    assert r.status_code == 201
    assert 'Subject name' in r.data['sheet_errors']['subjects']
    # cannot commit a sheet with a structural error unless valid_only (nothing valid then)
    assert c.post(f'{BASE}runs/{r.data["id"]}/commit/', {}, format='json').status_code == 409


def test_oversize_rejected(org_a, make_client, monkeypatch):
    c = make_client(org_a, 'school_admin')
    monkeypatch.setattr(parsing, 'MAX_FILE_BYTES', 100)
    r = c.post(BASE + 'runs/', {'file': csv_upload('x' * 500)}, format='multipart')
    assert r.status_code == 413


def test_too_many_rows_rejected(org_a, make_client, monkeypatch):
    c = make_client(org_a, 'school_admin')
    monkeypatch.setattr(parsing, 'MAX_TOTAL_ROWS', 3)
    r = upload(c)
    assert r.status_code == 400 and r.data['code'] == 'too_many_rows'


def test_zip_bomb_and_garbage_rejected(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    from django.core.files.uploadedfile import SimpleUploadedFile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('xl/big.xml', b'0' * (30 * 1024 * 1024))
    assert len(buf.getvalue()) < 5 * 1024 * 1024
    r = c.post(BASE + 'runs/', {'file': SimpleUploadedFile('b.xlsx', buf.getvalue())}, format='multipart')
    assert r.status_code == 400
    r = c.post(BASE + 'runs/', {'file': SimpleUploadedFile('b.xlsx', b'PKnot a zip')}, format='multipart')
    assert r.status_code == 400
    r = c.post(BASE + 'runs/', {'file': SimpleUploadedFile('b.exe', b'MZ')}, format='multipart')
    assert r.status_code == 400
    assert c.post(BASE + 'runs/', {}, format='multipart').data['code'] == 'no_file'


def test_formula_injection_stripped_and_exports_guarded(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    r = c.post(BASE + 'runs/', {'file': csv_upload('code,name\nX1,"=HYPERLINK(""http://evil"")"\n,@cmd\n'),
                                'dataset': 'subjects'}, format='multipart')
    assert r.status_code == 201
    row1 = [i for i in r.data['issues'] if i['row'] == 2][0]
    assert row1['data']['name'] == 'HYPERLINK("http://evil")'
    # failed row echoed into the error report is guarded too
    rep = c.get(f'{BASE}runs/{r.data["id"]}/errors/')
    ws = load_workbook(io.BytesIO(rep.content))['Subjects']
    assert ws['B2'].value in ('cmd', '')
    for row in ws.iter_rows(values_only=True):
        for v in row:
            assert not str(v or '').startswith(('=', '@', '+'))


def test_export_cell_keeps_numbers():
    assert parsing.export_cell('-1') == '-1'
    assert parsing.export_cell('=1+1') == '1+1'
    assert parsing.export_cell('+cmd') == 'cmd'
