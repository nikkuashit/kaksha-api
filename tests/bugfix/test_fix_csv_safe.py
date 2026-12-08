"""H3 / 3.8a / 3.8c: one shared formula-injection guard for every export, and safe Excel sheet titles."""
import csv
import io
from decimal import Decimal

import pytest

from kaksha.csv_safe import safe_cell, safe_row, safe_sheet_title
from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year

PAYLOADS = ['=1+cmd|x', '+1+HYPERLINK("http://e.x","a")', '-1+1', '\t=1+1', '\r=1+1', '@SUM(1)', '  =1+1', ' \t-2+3']


@pytest.mark.parametrize('payload', PAYLOADS)
def test_guard_quotes_every_formula_string(payload):
    assert safe_cell(payload) == "'" + payload


def test_guard_keeps_numbers_and_plain_text():
    assert safe_cell(-5) == -5 and safe_cell(-2.5) == -2.5 and safe_cell(Decimal('-3.10')) == Decimal('-3.10')
    assert safe_cell('Ram') == 'Ram' and safe_cell(None) == '' and safe_cell('a=b') == 'a=b'
    assert safe_row(['=x', 4]) == ["'=x", 4]
    assert safe_cell('-5') == "'-5"  # a string is never trusted, pass a number instead


def test_sheet_title_sanitised():
    assert safe_sheet_title('Q1 report? [draft]') == 'Q1 report draft'
    assert safe_sheet_title('a*b?c[d]e\\f/g:h') == 'abcdefgh'
    assert len(safe_sheet_title('x' * 80)) == 31
    assert safe_sheet_title('???') == 'Report' and safe_sheet_title(None) == 'Report'


def test_report_tools_renderers_csv_and_xlsx():
    from openpyxl import load_workbook
    from report_tools import renderers
    rows = [[p, -7, Decimal('-1.5')] for p in PAYLOADS]
    out = list(csv.reader(io.StringIO(renderers.render_csv('t', ['h', 'n', 'd'], rows).decode('utf-8-sig'))))
    for line, p in zip(out[1:], PAYLOADS):
        assert line[0] == "'" + p and line[1] == '-7'
    wb = load_workbook(io.BytesIO(renderers.render_excel('Q1 report? [draft]', ['h', 'n', 'd'], rows)))
    ws = wb.active
    assert ws.title == 'Q1 report draft'
    for i, p in enumerate(PAYLOADS, start=2):
        assert ws.cell(i, 1).value.startswith("'") and ws.cell(i, 2).value == -7


def test_audit_csv_cell_uses_shared_guard():
    from tenants.audit_views import _safe_cell
    assert _safe_cell('\t=1') == "'\t=1" and _safe_cell('\r=1') == "'\r=1" and _safe_cell(' =1') == "' =1"


@pytest.mark.django_db
def test_udise_exports_csv_and_xlsx(org_a, make_client):
    from openpyxl import load_workbook
    section = make_section(make_grade(make_year(org_a)))
    for p in PAYLOADS[:4]:
        st = make_student(org_a, section)
        type(st).objects.filter(pk=st.pk).update(first_name=p, last_name='X')
    admin = make_client(org_a, 'school_admin')
    r = admin.get('/compliance/udise/export/?file_format=csv')
    cells = [c for line in csv.reader(io.StringIO(r.content.decode('utf-8-sig'))) for c in line]
    names = [c for c in cells if 'cmd|x' in c or 'HYPERLINK' in c or c.lstrip("'").startswith(('-1', '\t', '\r'))]
    assert names and all(c.startswith("'") for c in names)
    x = admin.get('/compliance/udise/export/?file_format=xlsx')
    ws = load_workbook(io.BytesIO(x.content))['Enrolment']
    vals = [ws.cell(i, 1).value for i in range(2, ws.max_row + 1)]
    assert vals and all(str(v).startswith("'") for v in vals)


@pytest.mark.django_db
def test_tc_register_export_csv_and_xlsx(org_a, make_client):
    from openpyxl import load_workbook
    year = make_year(org_a)
    year.is_current = True
    year.save()
    section = make_section(make_grade(year))
    admin = make_client(org_a, 'school_admin')
    reasons = ['=1+cmd|x', '+1+HYPERLINK("u","a")', '-1+1', '\t=1', '\r=1']
    for p in reasons:
        s = make_student(org_a, section)
        r = admin.post('/compliance/certificates/', {'cert_type': 'tc', 'student': str(s.id), 'reason': p},
                       format='json')
        assert r.status_code == 201, r.content
    csv_rows = list(csv.reader(io.StringIO(admin.get('/compliance/certificates/export/').content.decode('utf-8-sig'))))
    got = [line[6] for line in csv_rows[1:]]
    assert len(got) == 5 and all(c.startswith("'") for c in got)
    ws = load_workbook(io.BytesIO(admin.get('/compliance/certificates/export/?file_format=xlsx').content)).active
    assert all(str(ws.cell(i, 7).value).startswith("'") for i in range(2, 7))
