"""Board-specific + bilingual report cards, school setting, co-scholastic grades."""
from decimal import Decimal

import pytest
from reportlab.pdfbase import pdfmetrics

from academics.models import SchoolSettings
from compliance.models import CoScholasticGrade
from reports import fonts
from reports.models import ReportCard, ReportCardTemplate
from reports.pdf_generator import ReportCardPDFGenerator, generate_combined_pdf
from tests.bugfix.acad_helpers import make_exam, make_exam_type, make_mark, make_subject
from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db


@pytest.fixture
def card(org_a):
    year = make_year(org_a)
    section = make_section(make_grade(year))
    student = make_student(org_a, section)
    et = make_exam_type(org_a)
    for _ in range(2):
        make_mark(make_exam(org_a, section=section, exam_type=et, year=year), student, 80)
    tpl = ReportCardTemplate.all_objects.create(organization=org_a, name='T', is_default=True, is_active=True)
    rc = ReportCard.objects.create(student=student, academic_year=year, section=section, term='Term 1',
                                   template=tpl, class_teacher_remarks='Good <b>work</b> & effort',
                                   days_present=90, total_days=100, attendance_percentage=Decimal('90'))
    rc.exam_types.set([et])
    return rc


def is_pdf(content):
    return bytes(content).startswith(b'%PDF')


@pytest.mark.parametrize('board', ['generic', 'cbse', 'icse', 'state'])
@pytest.mark.parametrize('language', ['en', 'en_hi'])
def test_every_board_and_language_generates(card, board, language):
    pdf = ReportCardPDFGenerator(card, board=board, language=language).generate()
    assert is_pdf(pdf.read())


def test_hindi_font_missing_falls_back_gracefully(card, monkeypatch):
    monkeypatch.setattr(fonts, '_candidate_paths', lambda: iter(['/nonexistent/font.ttf']))
    fonts.reset_cache()
    try:
        assert fonts.get_devanagari_font() is None
        pdf = ReportCardPDFGenerator(card, board='cbse', language='en_hi').generate()
        assert is_pdf(pdf.read())
    finally:
        fonts.reset_cache()


def test_hindi_font_is_embedded_when_available(card):
    fonts.reset_cache()
    name = fonts.get_devanagari_font()
    if name is None:
        pytest.skip('no Devanagari font on this machine')
    assert name in pdfmetrics.getRegisteredFontNames()
    raw = ReportCardPDFGenerator(card, board='cbse', language='en_hi').generate().read()
    assert is_pdf(raw) and len(raw) > 2000


def test_school_default_board_is_used_and_overridable(org_a, card):
    ss, _ = SchoolSettings.all_objects.get_or_create(organization=org_a)
    ss.report_card_board = 'icse'
    ss.report_card_language = 'en_hi'
    ss.save()
    gen = ReportCardPDFGenerator(card)
    assert (gen.board, gen.language) == ('icse', 'en_hi')
    gen = ReportCardPDFGenerator(card, board='cbse', language='en')
    assert (gen.board, gen.language) == ('cbse', 'en')


def test_combined_pdf_with_board(card):
    assert is_pdf(generate_combined_pdf([card, card], board='cbse', language='en_hi'))


def test_co_scholastic_grades_render_in_cbse(org_a, make_client, card):
    admin = make_client(org_a, 'school_admin')
    r = admin.post('/compliance/co-scholastic/bulk/', {
        'student': str(card.student_id), 'academic_year': str(card.academic_year_id), 'term': 'Term 1',
        'entries': [{'area': 'Art Education', 'grade': 'A'}, {'area': 'Discipline', 'grade': 'B', 'remarks': 'ok'}],
    }, format='json')
    assert r.status_code == 200 and len(r.json()) == 2
    # upsert, not duplicate
    admin.post('/compliance/co-scholastic/bulk/', {
        'student': str(card.student_id), 'academic_year': str(card.academic_year_id), 'term': 'Term 1',
        'entries': [{'area': 'Art Education', 'grade': 'C'}]}, format='json')
    assert CoScholasticGrade.all_objects.get(area='Art Education').grade == 'C'
    assert is_pdf(ReportCardPDFGenerator(card, board='cbse').generate().read())


def test_co_scholastic_tenant_isolation_and_roles(org_a, org_b, make_client, card):
    other = make_client(org_b, 'school_admin')
    body = {'student': str(card.student_id), 'academic_year': str(card.academic_year_id), 'term': 'T',
            'entries': [{'area': 'X', 'grade': 'A'}]}
    assert other.post('/compliance/co-scholastic/bulk/', body, format='json').status_code == 400
    assert make_client(org_a, 'parent').post('/compliance/co-scholastic/bulk/', body, format='json').status_code == 403
    admin = make_client(org_a, 'school_admin')
    admin.post('/compliance/co-scholastic/bulk/', body, format='json')
    assert other.get('/compliance/co-scholastic/').json() == []
    assert len(admin.get('/compliance/co-scholastic/').json()) == 1


def test_settings_endpoint_exposes_and_validates_board(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    r = admin.patch('/academics/school-settings/current/', {'report_card_board': 'cbse', 'report_card_language': 'en_hi'}, format='json')
    assert r.status_code == 200 and r.json()['report_card_board'] == 'cbse'
    assert admin.patch('/academics/school-settings/current/', {'report_card_board': 'nope'}, format='json').status_code == 400
    assert admin.get('/academics/school-settings/').json()['report_card_language'] == 'en_hi'


def test_download_endpoint_board_and_language_params(org_a, make_client, card):
    admin = make_client(org_a, 'school_admin')
    r = admin.get(f'/reports/report-cards/{card.id}/download/?board=cbse&language=en_hi')
    assert r.status_code == 200 and r['Content-Type'] == 'application/pdf' and r.content.startswith(b'%PDF')
    card.refresh_from_db()
    assert not card.pdf_file  # one-off render, not cached
