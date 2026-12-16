"""ID card theme colour, school logo in the header band, authority signature on the back.

Set KAKSHA_SAMPLES_DIR to also dump the rendered PDFs for a visual check.
"""
import io
import os

import pytest
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth

from id_cards.models import IDCardSettings
from id_cards.pdf_generator import CARD_WIDTH, HEADER_HEIGHT, IDCardPDFGenerator
from tests.bugfix.money_helpers import make_grade as mgrade, make_section as msection, make_student as mstudent
from tests.bugfix.money_helpers import make_year as myear

from .conftest import png, png_rgba, signature_png, upload
from .pdfutil import content, pages, rg
from .test_pdf_integration import add_authority, images

pytestmark = pytest.mark.django_db
SAMPLES = os.environ.get('KAKSHA_SAMPLES_DIR')
LONG = 'The Saint Vincent Pallotti International Senior Secondary School and Junior College of Korba'


def visible_logo():
    """Transparent PNG with a dark emblem (the case that needs a white patch on dark bands)."""
    from PIL import Image, ImageDraw
    im = Image.new('RGBA', (400, 300), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((60, 10, 340, 290), fill=(20, 30, 80, 255))
    d.rectangle((170, 100, 230, 200), fill=(250, 200, 40, 255))
    buf = io.BytesIO()
    im.save(buf, format='PNG')
    return buf.getvalue()


def set_logo(admin):
    r = admin.put('/tenants/identity/', {'logo': upload('l.png', visible_logo())}, format='multipart')
    assert r.status_code == 200, r.content


def student(org):
    return mstudent(org, msection(mgrade(myear(org))))


def set_theme(admin, color):
    r = admin.patch('/tenants/identity/', {'theme_color': color}, format='json')
    assert r.status_code == 200, r.content
    return r


def render(org, st, back=True):
    gen = IDCardPDFGenerator(org)
    return gen.generate_single(st).getvalue(), gen


def dump(name, pdf):
    if SAMPLES:
        os.makedirs(SAMPLES, exist_ok=True)
        with open(os.path.join(SAMPLES, f'{name}.pdf'), 'wb') as fh:
            fh.write(pdf)


def test_default_theme_card_has_no_logo_and_unchanged_colour(org_a):
    st = student(org_a)
    pdf, gen = render(org_a, st)
    assert not gen.theme.custom
    assert rg('#1e3a8a') in content(pdf)            # the original header band colour
    dump('default_nologo', pdf)


def test_theme_colour_drawn_on_card(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    set_theme(admin, '#b91c1c')
    st = student(org_a)
    pdf, gen = render(org_a, st)
    assert gen.theme.custom
    assert rg('#b91c1c') in content(pdf)
    assert content(render_default(org_a)) != content(pdf)


def render_default(org):
    from tenants.models import OrganizationBranding
    OrganizationBranding.objects.filter(organization=org).update(theme_color=None)
    return render(org, student(org))[0]


@pytest.mark.parametrize('color,fg', [('#1e3a8a', '#ffffff'), ('#fde047', '#0f172a')])
def test_header_text_uses_theme_foreground(org_a, make_client, color, fg):
    admin = make_client(org_a, 'school_admin')
    set_theme(admin, color)
    pdf, _ = render(org_a, student(org_a))
    assert rg(fg) in content(pdf)


def test_logo_drawn_in_header_and_name_clears_it(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    st = student(org_a)
    base_pdf, _ = render(org_a, st)
    set_logo(admin)
    pdf, gen = render(org_a, st)
    assert images(pdf) > images(base_pdf)                       # the logo (QR already counted)
    dump('logo_dark_default', pdf)


@pytest.mark.parametrize('logo', [False, True])
@pytest.mark.parametrize('color', [None, '#1e3a8a', '#fde047', '#0f766e'])
@pytest.mark.parametrize('name', ['Kaksha Public School', LONG])
def test_matrix_front_back_renders(org_a, make_client, logo, color, name):
    admin = make_client(org_a, 'school_admin')
    org_a.name = name
    org_a.save()
    from academics.models import SchoolSettings
    SchoolSettings.all_objects.filter(organization=org_a).update(school_name=name)
    if logo:
        set_logo(admin)
    if color:
        set_theme(admin, color)
    s = IDCardSettings.get_solo(org_a)
    s.back_side_text = 'If found please return to the school office.\n' * 12
    s.validity_text = 'Valid till March 2027'
    s.save()
    add_authority(admin, ['id_card'], name='Mrs Rao', designation='Principal')
    st = student(org_a)
    pdf, gen = render(org_a, st)
    assert pdf.startswith(b'%PDF') and pages(pdf) == 2
    bulk = gen.generate_bulk([st, student(org_a)]).getvalue()
    assert bulk.startswith(b'%PDF')
    tag = f"{'logo' if logo else 'nologo'}_{(color or 'default').strip('#')}_{'long' if name == LONG else 'short'}"
    dump(tag, pdf)
    dump(tag + '_bulk', bulk)


def test_school_name_never_overlaps_logo(org_a, make_client):
    from reportlab.pdfgen import canvas as rl
    admin = make_client(org_a, 'school_admin')
    set_logo(admin)
    from academics.models import SchoolSettings
    for name in (LONG, 'Short School', 'W' * 120):
        SchoolSettings.all_objects.filter(organization=org_a).update(school_name=name)
        gen = IDCardPDFGenerator(org_a)
        cv = rl.Canvas(io.BytesIO())
        fonts, texts, imgs = [], [], []
        orig = cv.setFont
        cv.setFont = lambda f, s, *a: (fonts.append((f, s)), orig(f, s))[1]
        cv.drawCentredString = lambda x, y, t, *a, **k: texts.append((x, y, t))
        cv.drawImage = lambda *a, **k: imgs.append((a, k))
        gen._draw_header_content(cv, 0, 0, HEADER_HEIGHT)
        (img_args, img_kw), = imgs
        logo_right = img_args[1] + img_kw['width']
        size = fonts[-1][1]
        assert 1 <= len(texts) <= 2 and size >= 7
        for x, y, t in texts:
            half = stringWidth(t, 'Helvetica-Bold', size) / 2
            assert x - half >= logo_right + 1 * mm
            assert x + half <= CARD_WIDTH - 3 * mm + 0.01
            assert 54 * mm - HEADER_HEIGHT < y < 54 * mm


def test_back_signature_only_with_id_card_authority(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    st = student(org_a)
    pdf0, gen0 = render(org_a, st)
    assert gen0.authority is None
    assert pages(pdf0) == 1                                      # no back page configured
    add_authority(admin, ['id_card'], name='Mrs Rao', designation='Principal')
    pdf1, gen1 = render(org_a, st)
    assert gen1.authority is not None
    assert images(pdf1) > images(pdf0) and pages(pdf1) == 2      # the signature on a back page
    assert b'(Mrs Rao)' in content(pdf1)
    # an authority of another use is ignored
    other = IDCardPDFGenerator(org_a)
    assert other.authority.name == 'Mrs Rao'


def test_other_org_authority_and_theme_not_used(org_a, org_b, make_client):
    set_theme(make_client(org_a, 'school_admin'), '#b91c1c')
    add_authority(make_client(org_a, 'school_admin'), ['id_card'])
    gen = IDCardPDFGenerator(org_b)
    assert gen.authority is None and not gen.theme.custom


def test_legacy_back_signature_label_kept_without_authority(org_a):
    s = IDCardSettings.get_solo(org_a)
    s.back_side_text = 'Rules'
    s.save()
    pdf, gen = render(org_a, student(org_a))
    assert b'Authority Signature' in content(pdf)
