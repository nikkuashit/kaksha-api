"""The DRAFT watermark: stamped on finished PDFs by the view, never on the stored copy, never on an issued certificate."""
import io

import pytest
from pypdf import PdfReader
from reportlab.pdfgen import canvas as rl_canvas

from kaksha import pdf_watermark
from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db


def sample_pdf(pages=2, size=(595, 842)):
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=size)
    for i in range(pages):
        c.drawString(72, 700, f'page {i}')
        c.showPage()
    c.save()
    return buf.getvalue()


class FakeRequest:
    def __init__(self, data=None, query=None):
        self.data, self.query_params = data or {}, query or {}


# ------------------------------------------------------------------ the module


def test_clean_trims_defaults_and_turns_off():
    assert pdf_watermark.clean(None) == {} and pdf_watermark.clean({'enabled': False}) == {} and pdf_watermark.clean('x') == {}
    assert pdf_watermark.clean({'enabled': True}) == {'enabled': True, 'text': 'DRAFT'}
    assert pdf_watermark.clean({'enabled': True, 'text': '  A   B '})['text'] == 'A B'
    assert len(pdf_watermark.clean({'enabled': True, 'text': 'x' * 200})['text']) == 60


def test_requested_reads_the_json_body_or_the_query_string():
    assert pdf_watermark.requested(FakeRequest({'watermark': {'enabled': True, 'text': 'COPY'}})) == {'enabled': True, 'text': 'COPY'}
    assert pdf_watermark.requested(FakeRequest(query={'watermark': '1'})) == {'enabled': True, 'text': 'DRAFT'}
    assert pdf_watermark.requested(FakeRequest(query={'watermark': 'true', 'watermark_text': 'PROOF'}))['text'] == 'PROOF'
    assert pdf_watermark.requested(FakeRequest(query={'watermark': '0'})) == {}
    assert pdf_watermark.requested(FakeRequest()) == {}


def test_apply_stamps_every_page_at_its_own_size_and_keeps_the_original_text():
    src = sample_pdf(pages=3)
    out = pdf_watermark.apply(src, {'enabled': True, 'text': 'DRAFT'})
    reader = PdfReader(io.BytesIO(out))
    assert len(reader.pages) == 3
    for i, page in enumerate(reader.pages):
        data = page.get_contents().get_data()
        assert b'(DRAFT) Tj' in data or b'DRAFT' in data
        assert f'page {i}'.encode() in data
    assert b'DRAFT' not in b''.join(p.get_contents().get_data() for p in PdfReader(io.BytesIO(src)).pages)


def test_apply_handles_mixed_page_sizes():
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=(595, 842))
    c.showPage()
    c.setPageSize((842, 595))
    c.showPage()
    c.save()
    out = PdfReader(io.BytesIO(pdf_watermark.apply(buf.getvalue(), {'enabled': True, 'text': 'DRAFT'})))
    assert [(round(float(p.mediabox.width)), round(float(p.mediabox.height))) for p in out.pages] == [(595, 842), (842, 595)]


def test_off_or_unreadable_input_comes_back_unchanged():
    src = sample_pdf()
    assert pdf_watermark.apply(src, {}) is src and pdf_watermark.apply(src, None) is src
    assert pdf_watermark.apply(b'not a pdf', {'enabled': True, 'text': 'DRAFT'}) == b'not a pdf'
    assert pdf_watermark.apply(b'', {'enabled': True, 'text': 'DRAFT'}) == b''


def test_hindi_text_never_breaks_the_stamp(monkeypatch):
    monkeypatch.setattr('reports.fonts.get_devanagari_font', lambda: None)
    out = pdf_watermark.apply(sample_pdf(1), {'enabled': True, 'text': 'मसौदा'})
    assert b'DRAFT' in PdfReader(io.BytesIO(out)).pages[0].get_contents().get_data()


# ------------------------------------------------------------------ the views


@pytest.fixture
def card_world(org_a):
    year = make_year(org_a)
    year.is_current = True
    year.save()
    section = make_section(make_grade(year))
    return make_student(org_a, section)


def has_stamp(pdf):
    return any(b'DRAFT' in p.get_contents().get_data() for p in PdfReader(io.BytesIO(pdf)).pages)


def test_a_single_id_card_is_stamped_only_when_asked(org_a, make_client, card_world):
    admin = make_client(org_a, 'school_admin')
    url = f'/id-cards/students/{card_world.id}/generate/'
    plain = admin.get(url)
    assert plain.status_code == 200 and not has_stamp(plain.content)
    stamped = admin.get(url + '?watermark=1')
    assert stamped.status_code == 200 and has_stamp(stamped.content)
    custom = admin.get(url + '?watermark=1&watermark_text=PROOF')
    assert b'PROOF' in b''.join(p.get_contents().get_data() for p in PdfReader(io.BytesIO(custom.content)).pages)


def test_an_issued_certificate_refuses_the_draft_mark(org_a, make_client, card_world):
    admin = make_client(org_a, 'school_admin')
    cert = admin.post('/compliance/certificates/', {'cert_type': 'tc', 'student': str(card_world.id), 'reason': 'Moving'}, format='json').json()
    assert admin.get(f"/compliance/certificates/{cert['id']}/pdf/").status_code == 200
    r = admin.get(f"/compliance/certificates/{cert['id']}/pdf/?watermark=1")
    assert r.status_code == 400 and 'cannot be marked as a draft' in r.json()['detail']


def test_report_tools_watermark_is_unchanged():
    from report_tools import renderers
    pdf = renderers.render('pdf', 'T', ['a'], [['1']], renderers.clean_watermark({'enabled': True, 'text': 'SECRET'}, 'S', 'u'))
    data = b''.join(p.get_contents().get_data() for p in PdfReader(io.BytesIO(pdf)).pages)
    assert b'SECRET' in data
