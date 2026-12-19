"""UDISE+-style export + validation screen."""
import csv
import io

import pytest

from academics.models import Parent, StudentParent
from compliance.models import StudentStatutoryProfile
from welfare.models import StudentCategory
from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db


@pytest.fixture
def kids(org_a):
    section = make_section(make_grade(make_year(org_a)))
    bare = make_student(org_a, section)
    full = make_student(org_a, section)
    StudentStatutoryProfile.all_objects.create(
        organization=org_a, student=full, social_category='obc', religion='Hindu', mother_tongue='Hindi',
        is_rte=True, previous_school='Old School')
    StudentCategory.all_objects.create(organization=org_a, student=full, category='rte', is_rte=True, rte_reference_no='R-1')
    father = Parent.objects.create(organization=org_a, first_name='Ram', last_name='Test', relation='father',
                                   email='r@x.com', phone='1', address_line1='x', city='c', state='s',
                                   postal_code='1')
    StudentParent.objects.create(student=full, parent=father, is_primary=True)
    return bare, full


def test_validation_lists_missing_fields_per_student(org_a, make_client, kids):
    bare, full = kids
    r = make_client(org_a, 'school_admin').get('/compliance/udise/validate/')
    assert r.status_code == 200
    body = r.json()
    assert 'not an official' in body['notice'].lower() or 'not an official' in body['notice']
    assert body['total'] == 2 and body['complete'] == 1 and body['incomplete'] == 1
    issue = body['issues'][0]
    assert issue['student_id'] == str(bare.id)
    assert {'social_category', 'religion', 'mother_tongue', 'guardian'} <= set(issue['missing'])


def test_csv_export_columns_and_only_complete(org_a, make_client, kids):
    admin = make_client(org_a, 'school_admin')
    r = admin.get('/compliance/udise/export/?file_format=csv')
    assert r.status_code == 200 and 'X-Export-Notice' in r
    rows = list(csv.reader(io.StringIO(r.content.decode('utf-8-sig'))))
    assert rows[0][0] == 'Student Name' and 'Social Category' in rows[0] and 'RTE Admission (Y/N)' in rows[0]
    assert not any('aadhaar' in h.lower() for h in rows[0])
    assert len(rows) == 3
    only = list(csv.reader(io.StringIO(admin.get(
        '/compliance/udise/export/?file_format=csv&only_complete=1').content.decode('utf-8-sig'))))
    assert len(only) == 2 and 'Ram Test' in only[1]


def test_xlsx_export_has_about_sheet(org_a, make_client, kids):
    from openpyxl import load_workbook
    r = make_client(org_a, 'school_admin').get('/compliance/udise/export/?file_format=xlsx')
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ['Enrolment', 'About']
    assert 'not an official' in wb['About']['B2'].value


def test_tenant_isolation_and_roles(org_a, org_b, make_client, kids):
    assert make_client(org_b, 'school_admin').get('/compliance/udise/validate/').json()['total'] == 0
    assert make_client(org_a, 'school_admin', header_org=org_b).get('/compliance/udise/validate/').status_code == 403
    assert make_client(org_a, 'parent').get('/compliance/udise/export/').status_code == 403
    assert make_client(org_a, 'school_staff').get('/compliance/udise/validate/').status_code == 403


def test_profile_edit_roundtrip_and_cross_tenant(org_a, org_b, make_client, kids):
    bare, _ = kids
    admin = make_client(org_a, 'school_admin')
    r = admin.put(f'/compliance/student-profiles/{bare.id}/', {
        'social_category': 'sc', 'religion': 'Hindu', 'mother_tongue': 'Hindi'}, format='json')
    assert r.status_code == 200 and r.json()['social_category'] == 'sc'
    assert admin.get(f'/compliance/student-profiles/{bare.id}/').json()['religion'] == 'Hindu'
    assert make_client(org_b, 'school_admin').put(
        f'/compliance/student-profiles/{bare.id}/', {'religion': 'x'}, format='json').status_code == 400
    assert admin.put(f'/compliance/student-profiles/{bare.id}/', {'social_category': 'zzz'},
                     format='json').status_code == 400


def test_formula_injection_neutralised():
    from compliance.udise import _safe
    assert _safe('=SUM(A1)').startswith("'") and _safe('Ram') == 'Ram' and _safe(-5) == -5
