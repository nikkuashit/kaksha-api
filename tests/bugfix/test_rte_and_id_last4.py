"""RTE status has one source (the welfare tag); ID numbers are last-4 only and only with a consent on record."""
import csv
import io
from datetime import date, timedelta

import pytest

from compliance.models import StudentStatutoryProfile
from tenants.models import AuditLog
from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year
from welfare.models import StudentCategory

pytestmark = pytest.mark.django_db


@pytest.fixture
def kid(org_a):
    return make_student(org_a, make_section(make_grade(make_year(org_a))))


def url(student):
    return f'/compliance/student-profiles/{student.id}/'


def put(client, student, **body):
    return client.put(url(student), body, format='json')


# ------------------------------------------------------------------ RTE


def test_rte_comes_from_the_welfare_tag_and_cannot_be_set_here(org_a, make_client, kid):
    admin = make_client(org_a, 'school_admin')
    r = put(admin, kid, social_category='obc', is_rte=True)
    assert r.status_code == 200 and r.json()['is_rte'] is False        # ignored: read-only here
    StudentCategory.all_objects.create(organization=org_a, student=kid, category='rte', is_rte=True, rte_reference_no='R-9')
    body = admin.get(url(kid)).json()
    assert body['is_rte'] is True and body['rte_reference_no'] == 'R-9'


def test_udise_has_the_reference_column_and_flags_a_missing_one(org_a, make_client, kid):
    StudentCategory.all_objects.create(organization=org_a, student=kid, category='rte', is_rte=True)
    admin = make_client(org_a, 'school_admin')
    issue = next(i for i in admin.get('/compliance/udise/validate/').json()['issues'] if i['student_id'] == str(kid.id))
    assert 'rte_reference_no' in issue['missing']
    StudentCategory.all_objects.filter(student=kid).update(rte_reference_no='R-7')
    rows = list(csv.reader(io.StringIO(admin.get('/compliance/udise/export/?file_format=csv').content.decode('utf-8-sig'))))
    head, row = rows[0], rows[1]
    assert 'RTE Reference No' in head and row[head.index('RTE Reference No')] == 'R-7' and row[head.index('RTE Admission (Y/N)')] == 'Y'


def test_a_legacy_profile_flag_counts_only_when_there_is_no_welfare_tag(org_a, make_client, kid):
    StudentStatutoryProfile.all_objects.create(organization=org_a, student=kid, is_rte=True)
    admin = make_client(org_a, 'school_admin')
    assert admin.get(url(kid)).json()['is_rte'] is True
    StudentCategory.all_objects.create(organization=org_a, student=kid, category='general', is_rte=False)
    assert admin.get(url(kid)).json()['is_rte'] is False


def test_the_migration_copies_profile_only_rte_flags_to_welfare(org_a, kid):
    import importlib
    from django.apps import apps
    StudentStatutoryProfile.all_objects.create(organization=org_a, student=kid, is_rte=True)
    mod = importlib.import_module('compliance.migrations.0003_id_last4_and_consent')

    class Schema:
        pass
    mod.copy_rte_to_welfare(apps, Schema())
    tag = StudentCategory.all_objects.get(student=kid)
    assert tag.is_rte and tag.category == 'rte'
    mod.copy_rte_to_welfare(apps, Schema())                              # safe to repeat
    assert StudentCategory.all_objects.filter(student=kid).count() == 1


# ------------------------------------------------------------------ ID last 4 and consent


def test_only_the_last_four_digits_are_accepted(org_a, make_client, kid):
    admin = make_client(org_a, 'school_admin')
    base = dict(id_consent=True, id_consent_source='paper')
    for bad, word in (('123456789012', 'last 4 digits'), ('12', 'exactly 4'), ('12ab', 'Digits only')):
        r = put(admin, kid, aadhaar_last4=bad, **base)
        assert r.status_code == 400 and word in str(r.json()['aadhaar_last4']), bad
    assert not StudentStatutoryProfile.all_objects.filter(student=kid).exclude(aadhaar_last4='').exists()
    ok = put(admin, kid, aadhaar_last4='12 34', **base)
    assert ok.status_code == 200 and ok.json()['aadhaar_last4'] == '1234'


def test_a_number_needs_a_consent_with_a_source_and_a_sane_date(org_a, make_client, kid):
    admin = make_client(org_a, 'school_admin')
    assert 'consent' in str(put(admin, kid, aadhaar_last4='1234').json()['aadhaar_last4'])
    assert 'id_consent_source' in put(admin, kid, aadhaar_last4='1234', id_consent=True).json()
    future = (date.today() + timedelta(days=3)).isoformat()
    assert 'id_consent_on' in put(admin, kid, aadhaar_last4='1234', id_consent=True, id_consent_source='paper', id_consent_on=future).json()
    r = put(admin, kid, aadhaar_last4='1234', id_consent=True, id_consent_source='admission_form')
    body = r.json()
    assert r.status_code == 200 and body['id_consent_on'] == date.today().isoformat() and body['id_consent_withdrawn_on'] is None


def test_withdrawing_consent_clears_the_digits_and_stamps_the_date(org_a, make_client, kid):
    admin = make_client(org_a, 'school_admin')
    put(admin, kid, aadhaar_last4='9876', id_consent=True, id_consent_source='paper')
    r = put(admin, kid, id_consent=False)
    body = r.json()
    assert r.status_code == 200 and body['aadhaar_last4'] == '' and body['id_consent'] is False
    assert body['id_consent_withdrawn_on'] == date.today().isoformat()
    assert StudentStatutoryProfile.all_objects.get(student=kid).aadhaar_last4 == ''


def test_other_profile_fields_can_still_be_saved_without_any_id(org_a, make_client, kid):
    admin = make_client(org_a, 'school_admin')
    r = put(admin, kid, religion='Hindu', mother_tongue='Hindi', social_category='general')
    assert r.status_code == 200 and r.json()['aadhaar_last4'] == '' and r.json()['religion'] == 'Hindu'


def test_the_audit_row_masks_the_digits(org_a, make_client, kid):
    admin = make_client(org_a, 'school_admin')
    put(admin, kid, aadhaar_last4='4321', id_consent=True, id_consent_source='paper')
    row = AuditLog.objects.filter(organization=org_a, action='statutory_profile_update').latest('id')
    assert "'aadhaar_last4': '****'" in str(row.changes) and '4321' not in str(row.changes)


def test_only_a_school_admin_of_that_school_can_touch_it(org_a, org_b, make_client, kid):
    for role in ('school_staff', 'parent', 'student'):
        assert make_client(org_a, role).get(url(kid)).status_code == 403, role
    assert make_client(org_b, 'school_admin').get(url(kid)).status_code in (400, 404)
    assert make_client(org_b, 'school_admin').put(url(kid), {'religion': 'x'}, format='json').status_code in (400, 404)


def test_the_number_is_never_in_the_udise_export_or_the_student_api(org_a, make_client, kid):
    admin = make_client(org_a, 'school_admin')
    put(admin, kid, aadhaar_last4='5555', id_consent=True, id_consent_source='paper')
    csv_text = admin.get('/compliance/udise/export/?file_format=csv').content.decode('utf-8-sig')
    assert '5555' not in csv_text and 'aadhaar' not in csv_text.lower()
    student_json = admin.get(f'/academics/students/{kid.id}/').content.decode()
    assert '5555' not in student_json and 'aadhaar' not in student_json.lower()
    parent_json = make_client(org_a, 'school_staff').get('/academics/students/').content.decode()
    assert '5555' not in parent_json


# ------------------------------------------------------------------ import columns (RTE, reference, category)


def _import(client, rows):
    from tests.bugfix import test_student_import as ti
    pre = ti.preview(client, rows)
    assert pre.status_code == 200, pre.content
    done = ti.commit(client, pre.json()['token'])
    assert done.status_code == 200, done.content
    return pre.json()


def test_import_sets_rte_reference_and_category(org_a, make_client):
    from academics.models import Student
    from tests.bugfix import test_student_import as ti
    from tests.bugfix.acad_people_helpers import make_section, make_year
    section = make_section(org_a, year=make_year(org_a), number=5, name='A')
    admin = make_client(org_a, 'school_admin')
    _import(admin, [ti.row(rte='Yes', rte_reference_no='RTE-2024-77', social_category='OBC')])
    student = Student.all_objects.get(admission_number='A001')
    tag = StudentCategory.all_objects.get(student=student)
    assert tag.is_rte and tag.category == 'rte' and tag.rte_reference_no == 'RTE-2024-77'
    assert StudentStatutoryProfile.all_objects.get(student=student).social_category == 'obc'
    assert section.id == student.current_section_id


def test_import_blank_columns_leave_existing_values_alone_and_no_turns_rte_off(org_a, make_client):
    from academics.models import Student
    from tests.bugfix import test_student_import as ti
    from tests.bugfix.acad_people_helpers import make_section, make_year
    make_section(org_a, year=make_year(org_a), number=5, name='A')
    admin = make_client(org_a, 'school_admin')
    _import(admin, [ti.row(rte='Yes', rte_reference_no='R-1')])
    student = Student.all_objects.get(admission_number='A001')
    from tests.bugfix import test_student_import as ti2
    pre = ti2.preview(admin, [ti.row()], update_existing='true')
    ti2.commit(admin, pre.json()['token'])
    assert StudentCategory.all_objects.get(student=student).is_rte is True
    pre = ti2.preview(admin, [ti.row(rte='No')], update_existing='true')
    ti2.commit(admin, pre.json()['token'])
    tag = StudentCategory.all_objects.get(student=student)
    assert tag.is_rte is False and tag.category == 'general'


def test_import_warns_on_a_bad_value_but_still_imports(org_a, make_client):
    from tests.bugfix import test_student_import as ti
    from tests.bugfix.acad_people_helpers import make_section, make_year
    make_section(org_a, year=make_year(org_a), number=5, name='A')
    admin = make_client(org_a, 'school_admin')
    body = _import(admin, [ti.row(rte='maybe', social_category='royal')])
    text = str(body)
    assert 'RTE must be Yes or No' in text and 'Unrecognised category' in text
    assert not StudentCategory.all_objects.exists()


def test_import_rte_yes_without_reference_is_a_warning(org_a, make_client):
    from tests.bugfix import test_student_import as ti
    from tests.bugfix.acad_people_helpers import make_section, make_year
    make_section(org_a, year=make_year(org_a), number=5, name='A')
    body = _import(make_client(org_a, 'school_admin'), [ti.row(rte='Yes')])
    assert 'no reference number' in str(body)


# ------------------------------------------------------------------ RTE in lists


def test_students_list_filters_rte_for_admin_and_clerk_only(org_a, make_client):
    section = make_section(make_grade(make_year(org_a)))
    rte_kid, other = make_student(org_a, section), make_student(org_a, section)
    StudentCategory.all_objects.create(organization=org_a, student=rte_kid, category='rte', is_rte=True, rte_reference_no='R-1')
    for role in ('school_admin', 'clerk'):
        got = make_client(org_a, role).get('/academics/students/?rte=true').json()
        ids = [s['id'] for s in (got['results'] if isinstance(got, dict) else got)]
        assert ids == [str(rte_kid.id)], role
    teacher = make_client(org_a, 'school_staff').get('/academics/students/?rte=true').json()
    ids = [s['id'] for s in (teacher['results'] if isinstance(teacher, dict) else teacher)]
    assert str(other.id) in ids                      # the filter is ignored for roles that may not see RTE status


def test_report_builder_has_an_rte_column_and_filter(org_a, make_client):
    section = make_section(make_grade(make_year(org_a)))
    a, b = make_student(org_a, section), make_student(org_a, section)
    StudentCategory.all_objects.create(organization=org_a, student=a, category='rte', is_rte=True)
    admin = make_client(org_a, 'school_admin')
    body = {'entity': 'students', 'columns': ['admission_number', 'rte'], 'filters': {}}
    rows = admin.post('/report-tools/custom-lists/preview/', body, format='json').json()
    text = str(rows)
    assert 'Yes' in text and 'No' in text
    body['filters'] = {'rte': 'true'}
    only = str(admin.post('/report-tools/custom-lists/preview/', body, format='json').json())
    assert a.admission_number in only and b.admission_number not in only


def test_the_report_builder_never_offers_an_id_number(org_a, make_client):
    cat = make_client(org_a, 'school_admin').get('/report-tools/custom-lists/catalog/').json()
    text = str(cat).lower()
    assert 'aadhaar' not in text and 'last4' not in text


# ------------------------------------------------------------------ admission form


def _admit(client, section, **kw):
    from tests.bugfix.test_id_card_auto_issue import admit
    return admit(client, section, **kw)


def test_admission_records_rte_reference_and_category(org_a, make_client):
    from tests.bugfix.acad_people_helpers import make_section
    admin = make_client(org_a, 'school_admin')
    r = _admit(admin, make_section(org_a), is_rte=True, rte_reference_no='RTE-55', social_category='sc')
    assert r.status_code == 201, r.content
    tag = StudentCategory.all_objects.get(student_id=r.data['id'])
    assert tag.is_rte and tag.category == 'rte' and tag.rte_reference_no == 'RTE-55'
    assert StudentStatutoryProfile.all_objects.get(student_id=r.data['id']).social_category == 'sc'


def test_admission_rte_needs_a_reference_number(org_a, make_client):
    from tests.bugfix.acad_people_helpers import make_section
    r = _admit(make_client(org_a, 'school_admin'), make_section(org_a), is_rte=True)
    assert r.status_code == 400 and 'rte_reference_no' in str(r.json())
    assert not StudentCategory.all_objects.exists()


def test_a_plain_admission_adds_no_category_rows_and_a_bad_category_is_refused(org_a, make_client):
    from tests.bugfix.acad_people_helpers import make_section
    admin = make_client(org_a, 'school_admin')
    assert _admit(admin, make_section(org_a)).status_code == 201
    assert not StudentCategory.all_objects.exists() and not StudentStatutoryProfile.all_objects.exists()
    assert _admit(admin, make_section(org_a), social_category='royal').status_code == 400
