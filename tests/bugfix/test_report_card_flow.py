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


# ------------------------------------------------------------------ the exam type list on the Report Cards screen

TYPES = '/reports/report-cards/exam-types/'


def test_exam_types_lists_what_applies_to_the_section_even_when_nothing_is_published(org_a, make_client, school):
    r = make_client(org_a, 'school_admin').get(TYPES, {'section_id': str(school['section'].id), 'academic_year_id': str(school['year'].id)})
    assert r.status_code == 200
    rows = r.json()['results']
    assert [(x['id'], x['exams'], x['published']) for x in rows] == [(str(school['etype'].id), 1, 0)]


def test_a_class_wide_exam_shows_up_for_each_section_of_the_class(org_a, make_client, school):
    other_type = make_exam_type(org_a)
    make_exam(org_a, section=None, grade=school['section'].grade, subject=make_subject(org_a), exam_type=other_type, year=school['year'])
    rows = make_client(org_a, 'school_admin').get(TYPES, {'section_id': str(school['section'].id)}).json()['results']
    assert {x['id'] for x in rows} == {str(school['etype'].id), str(other_type.id)}
    sibling = make_section(org_a, school['section'].grade, name='B')
    rows_b = make_client(org_a, 'school_admin').get(TYPES, {'section_id': str(sibling.id)}).json()['results']
    assert [x['id'] for x in rows_b] == [str(other_type.id)]         # only the class-wide one applies to B


def test_counts_published_exams_and_leaves_out_inactive_types_and_other_classes(org_a, make_client, school):
    from academics.models import Exam, ExamType
    Exam.objects.filter(exam_type=school['etype']).update(is_published=True)
    dead = make_exam_type(org_a)
    ExamType.all_objects.filter(pk=dead.pk).update(is_active=False)
    make_exam(org_a, section=school['section'], subject=make_subject(org_a), exam_type=dead, year=school['year'])
    elsewhere = make_section(org_a, make_grade(org_a, school['year'], number=9))
    make_exam(org_a, section=elsewhere, subject=make_subject(org_a), exam_type=make_exam_type(org_a), year=school['year'])
    rows = make_client(org_a, 'school_admin').get(TYPES, {'section_id': str(school['section'].id)}).json()['results']
    assert [(x['id'], x['published']) for x in rows] == [(str(school['etype'].id), 1)]


def test_exam_types_needs_a_section_and_stays_inside_the_school(org_a, org_b, make_client, school):
    admin = make_client(org_a, 'school_admin')
    assert admin.get(TYPES).status_code == 400
    assert admin.get(TYPES, {'section_id': 'nope'}).status_code == 404
    assert make_client(org_b, 'school_admin').get(TYPES, {'section_id': str(school['section'].id)}).status_code == 404
    for role in ('parent', 'student'):
        assert make_client(org_a, role).get(TYPES, {'section_id': str(school['section'].id)}).status_code == 403, role
    assert make_client(org_a, 'school_staff').get(TYPES, {'section_id': str(school['section'].id)}).status_code == 200


# ------------------------------------------------------------------ one report card per student per academic year

def test_the_yearly_card_grows_as_exams_are_added_and_stays_one_card(org_a, make_client, school):
    from tests.identity.pdfutil import content
    admin = make_client(org_a, 'school_admin')
    student = school['students'][0]
    unit, half = school['etype'], make_exam_type(org_a)
    term = school['year'].name                                    # the card is for the academic year, not for one exam

    def generate(types):
        return admin.post(GEN, body(school, term=term, exam_type_ids=[str(t.id) for t in types]), format='json').json()['report_cards'][0]

    first = generate([unit])
    card = ReportCard.objects.get(pk=first['id'])
    assert card.exam_types.count() == 1 and float(card.max_marks) == 100.0

    exam2 = make_exam(org_a, section=school['section'], subject=make_subject(org_a), exam_type=half, year=school['year'])
    make_mark(exam2, student, 60)
    second = generate([unit, half])
    assert second['id'] == first['id'] and ReportCard.objects.filter(student=student, academic_year=school['year']).count() == 1
    card.refresh_from_db()
    assert card.exam_types.count() == 2 and float(card.max_marks) == 200.0 and float(card.total_marks) == 100.0

    pdf = admin.get(f"/reports/report-cards/{first['id']}/download/")
    assert pdf.status_code == 200 and pdf.content.startswith(b'%PDF')


def test_every_exam_type_of_the_year_is_a_column_in_the_pdf(org_a, make_client, school):
    from reports.pdf_generator import ReportCardPDFGenerator
    from tests.identity.pdfutil import content
    types = [school['etype'], make_exam_type(org_a), make_exam_type(org_a), make_exam_type(org_a)]
    for t in types[1:]:
        make_mark(make_exam(org_a, section=school['section'], subject=make_subject(org_a), exam_type=t, year=school['year']),
                  school['students'][0], 50)
    admin = make_client(org_a, 'school_admin')
    card_id = admin.post(GEN, body(school, term=school['year'].name, exam_type_ids=[str(t.id) for t in types]), format='json').json()['report_cards'][0]['id']
    card = ReportCard.objects.get(pk=card_id)
    pdf = ReportCardPDFGenerator(card, card.template, 'generic', 'en').generate().read()
    text = content(pdf).decode('latin-1')
    for t in types:
        assert t.name in text, t.name                                   # one marks column per exam type
    assert card.exam_types.count() == 4


def test_the_overall_subject_grade_uses_the_schools_scale_not_the_first_grade(org_a, make_client, school):
    from academics.models import GradingSystem
    from reports.pdf_generator import ReportCardPDFGenerator
    from tests.identity.pdfutil import content
    GradingSystem.all_objects.create(organization=org_a, name='Mine', grade_name='ZETA', min_percentage=0, max_percentage=100,
                                     is_default=True, is_active=True)
    admin = make_client(org_a, 'school_admin')
    card_id = admin.post(GEN, body(school), format='json').json()['report_cards'][0]['id']
    card = ReportCard.objects.get(pk=card_id)
    assert b'ZETA' in content(ReportCardPDFGenerator(card, card.template, 'generic', 'en').generate().read())
