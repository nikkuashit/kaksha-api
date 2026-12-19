"""The Report Cards screen: generate (step 1) and download (step 2), for one student and for a whole section.

A new school has NO report card template (only the demo seed script made one), so generating used to fail with
"No template specified and no default template found" and the screen only said "Failed to download".
"""
import pytest

from reports.models import ReportCard, ReportCardTemplate
from tests.bugfix.acad_helpers import make_exam, make_exam_type, make_grade, make_mark, make_section, make_student, make_subject, make_year

pytestmark = pytest.mark.django_db
GEN = '/reports/report-cards/generate/'
BULK = '/reports/report-cards/generate-bulk/'


@pytest.fixture
def school(org_a):
    year = make_year(org_a, current=True)
    section = make_section(org_a, make_grade(org_a, year))
    etype = make_exam_type(org_a)
    students = [make_student(org_a, section, roll=str(i + 1)) for i in range(2)]
    exam = make_exam(org_a, section=section, subject=make_subject(org_a), exam_type=etype, year=year)
    for s in students:
        make_mark(exam, s, 40)
    return {'year': year, 'section': section, 'etype': etype, 'students': students}


def body(school, **kw):
    return {'student_id': str(school['students'][0].id), 'academic_year_id': str(school['year'].id),
            'term': 'Term 1', 'exam_type_ids': [str(school['etype'].id)], **kw}


def test_a_school_with_no_template_can_still_generate_and_download_one_report_card(org_a, make_client, school):
    assert not ReportCardTemplate.all_objects.filter(organization=org_a).exists()
    admin = make_client(org_a, 'school_admin')
    r = admin.post(GEN, body(school), format='json')
    assert r.status_code == 201, r.content
    card_id = r.json()['report_cards'][0]['id']
    pdf = admin.get(f'/reports/report-cards/{card_id}/download/')
    assert pdf.status_code == 200 and pdf.content.startswith(b'%PDF')
    tpl = ReportCardTemplate.all_objects.get(organization=org_a)
    assert tpl.is_default and tpl.is_active and tpl.name == 'Standard Report Card'


def test_the_default_template_is_made_once_and_never_replaces_one_the_school_chose(org_a, make_client, school):
    admin = make_client(org_a, 'school_admin')
    mine = ReportCardTemplate.all_objects.create(organization=org_a, name='Ours', is_default=True, is_active=True)
    assert admin.post(GEN, body(school), format='json').status_code == 201
    assert admin.post(GEN, body(school, term='Term 2'), format='json').status_code == 201
    assert list(ReportCardTemplate.all_objects.filter(organization=org_a)) == [mine]


def test_an_inactive_only_template_gets_a_working_default_instead_of_an_error(org_a, make_client, school):
    ReportCardTemplate.all_objects.create(organization=org_a, name='Old', is_default=True, is_active=False)
    r = make_client(org_a, 'school_admin').post(GEN, body(school), format='json')
    assert r.status_code == 201, r.content


def test_a_whole_section_downloads_as_one_pdf_with_no_template(org_a, make_client, school):
    admin = make_client(org_a, 'school_admin')
    r = admin.post(BULK, {'section_id': str(school['section'].id), 'academic_year_id': str(school['year'].id),
                          'term': 'Term 1', 'exam_type_ids': [str(school['etype'].id)]}, format='json')
    assert r.status_code == 200, r.content
    assert r['Content-Type'] == 'application/pdf' and r.content.startswith(b'%PDF')
    assert ReportCard.objects.filter(section=school['section']).count() == 2


def test_the_section_endpoint_of_generate_also_works(org_a, make_client, school):
    r = make_client(org_a, 'school_admin').post(GEN, {
        'section_id': str(school['section'].id), 'academic_year_id': str(school['year'].id),
        'term': 'Term 1', 'exam_type_ids': [str(school['etype'].id)]}, format='json')
    assert r.status_code == 201 and r.json()['count'] == 2


def test_another_schools_template_is_never_used(org_a, org_b, make_client, school):
    theirs = ReportCardTemplate.all_objects.create(organization=org_b, name='Theirs', is_default=True, is_active=True)
    r = make_client(org_a, 'school_admin').post(GEN, body(school), format='json')
    assert r.status_code == 201
    assert ReportCard.objects.get(student=school['students'][0]).template_id != theirs.id


def test_a_card_whose_template_was_deleted_still_downloads(org_a, make_client, school):
    admin = make_client(org_a, 'school_admin')
    card_id = admin.post(GEN, body(school), format='json').json()['report_cards'][0]['id']
    ReportCardTemplate.all_objects.filter(organization=org_a).delete()
    ReportCard.objects.filter(pk=card_id).update(template=None)
    r = admin.get(f'/reports/report-cards/{card_id}/download/')
    assert r.status_code == 200 and r.content.startswith(b'%PDF')
    assert ReportCardTemplate.all_objects.filter(organization=org_a, is_default=True).count() == 1
