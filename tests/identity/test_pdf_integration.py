"""Logo + signature blocks in every PDF, with and without assets; escaping; cache invalidation."""
from datetime import date
from decimal import Decimal

import pytest

from fees.models import FeePayment
from fees.models_heads import ReceiptTemplate
from kaksha import branding_assets as ba
from reports.models import ReportCard, ReportCardTemplate
from reports.pdf_generator import ReportCardPDFGenerator
from tests.bugfix.money_helpers import make_fee
from tests.bugfix.money_helpers import make_grade as mgrade, make_section as msection, make_student as mstudent
from tests.bugfix.money_helpers import make_year as myear

from .conftest import png, png_rgba, signature_png, upload

pytestmark = pytest.mark.django_db
AUTH = '/tenants/authorities/'
EVIL = '<b>Mrs <i>Rao & <script>x</script>'


def images(pdf):
    assert pdf.startswith(b'%PDF')
    return pdf.count(b'/Subtype /Image')


def set_logo(admin):
    r = admin.put('/tenants/identity/', {'logo': upload('l.png', png_rgba((300, 300)))}, format='multipart')
    assert r.status_code == 200, r.content


def add_authority(admin, uses, name='Mrs Rao', designation='Principal', signed=True, default=False):
    a = admin.post(AUTH, {'name': name, 'designation': designation, 'uses': uses, 'is_default': default},
                   format='json').json()
    if signed:
        r = admin.post(f"{AUTH}{a['id']}/signature/", {'file': upload('s.png', signature_png()), 'consent': 'true'},
                       format='multipart')
        assert r.status_code == 200, r.content
    return a


# ---- helper module ---------------------------------------------------------------------
def test_helpers_degrade_gracefully(org_a):
    assert ba.get_logo_image(org_a, 100, 100) is None
    assert ba.get_logo_image(None, 100, 100) is None
    assert ba.authority_block(org_a, 'receipt', 200) is None
    block = ba.get_signature_block(org_a, 'receipt', 200, 'Principal')      # blank-line fallback
    assert block.wrap(200, 500)
    assert ba.branding_version(org_a)


def test_pick_authority_default_then_first_active(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    first = add_authority(admin, ['receipt'], 'First', signed=False)
    second = add_authority(admin, ['receipt'], 'Second', signed=False)
    assert str(ba.pick_authority(org_a, 'receipt').pk) == first['id']
    admin.patch(f"{AUTH}{second['id']}/", {'is_default': True}, format='json')
    assert str(ba.pick_authority(org_a, 'receipt').pk) == second['id']
    admin.delete(f"{AUTH}{second['id']}/")
    assert str(ba.pick_authority(org_a, 'receipt').pk) == first['id']
    assert ba.pick_authority(org_a, 'certificate') is None


def test_logo_image_fits_box(org_a, make_client):
    set_logo(make_client(org_a, 'school_admin'))
    img = ba.get_logo_image(org_a, 72, 36)
    assert img is not None and img.drawWidth <= 72.01 and img.drawHeight <= 36.01


def test_org_isolation_in_helpers(org_a, org_b, make_client):
    add_authority(make_client(org_a, 'school_admin'), ['receipt'])
    set_logo(make_client(org_a, 'school_admin'))
    assert ba.pick_authority(org_b, 'receipt') is None and ba.get_logo_image(org_b, 50, 50) is None


def test_branding_version_changes(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    v0 = ba.branding_version(org_a)
    set_logo(admin)
    v1 = ba.branding_version(org_a)
    a = add_authority(admin, ['report_card'], signed=False)
    v2 = ba.branding_version(org_a)
    admin.post(f"{AUTH}{a['id']}/signature/", {'file': upload('s.png', signature_png()), 'consent': 'true'},
               format='multipart')
    v3 = ba.branding_version(org_a)
    admin.delete(f"{AUTH}{a['id']}/")
    v4 = ba.branding_version(org_a)
    assert len({v0, v1, v2, v3, v4}) == 5
    assert ba.branding_version(org_a) == v4


# ---- report cards ----------------------------------------------------------------------
def card(org, **kw):
    year = myear(org)
    section = msection(mgrade(year))
    student = mstudent(org, section)
    tpl = ReportCardTemplate.all_objects.create(organization=org, name='T', is_default=True, is_active=True,
                                                show_school_logo=True)
    return ReportCard.objects.create(student=student, academic_year=year, section=section, term='Term 1',
                                     template=tpl, **kw), tpl


@pytest.mark.parametrize('board,lang', [('generic', 'en'), ('cbse', 'en'), ('icse', 'en_hi')])
def test_report_card_logo_and_signature(org_a, make_client, board, lang):
    admin = make_client(org_a, 'school_admin')
    rc, tpl = card(org_a)
    bare = ReportCardPDFGenerator(rc, tpl, board, lang).generate().read()
    base = images(bare)
    set_logo(admin)
    with_logo = images(ReportCardPDFGenerator(rc, tpl, board, lang).generate().read())
    assert with_logo > base
    add_authority(admin, ['report_card'])
    full = ReportCardPDFGenerator(rc, tpl, board, lang).generate().read()
    assert images(full) > with_logo and b'Mrs Rao' not in bare


def test_report_card_logo_respects_template_flag(org_a, make_client):
    set_logo(make_client(org_a, 'school_admin'))
    rc, tpl = card(org_a)
    tpl.show_school_logo = False
    tpl.save()
    assert images(ReportCardPDFGenerator(rc, tpl, 'generic', 'en').generate().read()) == 0


@pytest.mark.parametrize('board', ['generic', 'cbse'])
def test_report_card_escapes_authority_text(org_a, make_client, board):
    admin = make_client(org_a, 'school_admin')
    rc, tpl = card(org_a)
    add_authority(admin, ['report_card'], name=EVIL, designation='Head & <u>Co', signed=True)
    pdf = ReportCardPDFGenerator(rc, tpl, board, 'en').generate().read()
    assert pdf.startswith(b'%PDF')


def test_report_card_other_use_authority_not_printed(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    rc, tpl = card(org_a)
    base = images(ReportCardPDFGenerator(rc, tpl, 'generic', 'en').generate().read())
    add_authority(admin, ['receipt'])
    assert images(ReportCardPDFGenerator(rc, tpl, 'generic', 'en').generate().read()) == base


def test_report_card_download_cache_invalidates(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    rc, _ = card(org_a)
    url = f'/reports/report-cards/{rc.id}/download/'
    r1 = admin.get(url)
    assert r1.status_code == 200 and admin.get(url).content == r1.content      # cached while unchanged
    rc.refresh_from_db()
    name1 = rc.pdf_file.name
    set_logo(admin)
    r2 = admin.get(url)
    assert r2.status_code == 200 and r2.content != r1.content and images(r2.content) > images(r1.content)
    rc.refresh_from_db()
    name2 = rc.pdf_file.name
    assert name2 != name1 and admin.get(url).content == r2.content
    a = add_authority(admin, ['report_card'], signed=False)
    r3 = admin.get(url)
    assert r3.content != r2.content and b'Mrs Rao' in _uncompressed(r3.content)
    admin.post(f"{AUTH}{a['id']}/signature/", {'file': upload('s.png', signature_png()), 'consent': 'true'},
               format='multipart')
    r4 = admin.get(url)
    assert images(r4.content) > images(r3.content)
    admin.delete(f"{AUTH}{a['id']}/")
    r5 = admin.get(url)
    assert images(r5.content) < images(r4.content)
    rc.refresh_from_db()
    assert rc.pdf_file.name.endswith('_generic_en.pdf')


# ---- fee receipts ----------------------------------------------------------------------
def receipt(org_a):
    from fees.pdf_generator import generate_receipt_pdf
    fee = make_fee(org_a)
    pay = FeePayment.objects.create(student_fee=fee, amount=Decimal('10'), payment_date=date.today())
    return lambda: generate_receipt_pdf(pay)


def test_receipt_identity_logo_and_signature(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    gen = receipt(org_a)
    base = images(gen())
    set_logo(admin)
    with_logo = images(gen())
    assert with_logo > base
    add_authority(admin, ['receipt'], name=EVIL)
    assert images(gen()) > with_logo


def test_receipt_template_logo_wins_over_identity_and_signatory_fallback(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    gen = receipt(org_a)
    tpl = ReceiptTemplate.all_objects.create(organization=org_a, signatory_name='Typed Signatory',
                                             signatory_title='Accountant')
    tpl.logo.save('t.png', upload('t.png', png((60, 60))))
    with_tpl_logo = images(gen())
    set_logo(admin)
    assert images(gen()) == with_tpl_logo            # template logo kept, identity logo not added too
    # signatory text is the fallback when no authority exists, and is replaced when one does
    from fees.pdf_generator import render_receipt, sample_context
    pdf = render_receipt(sample_context(), org_a, tpl)
    assert b'Typed Signatory' in _uncompressed(pdf)
    add_authority(admin, ['receipt'], name='Real Authority')
    pdf2 = render_receipt(sample_context(), org_a, tpl)
    text = _uncompressed(pdf2)
    assert b'Real Authority' in text and b'Typed Signatory' not in text


def _uncompressed(pdf):
    """Page content streams are ASCII85+Flate: decode them for text assertions."""
    import re
    import zlib
    import base64
    out = b''
    for m in re.finditer(rb'stream\r?\n(.*?)endstream', pdf, re.S):
        raw = m.group(1).strip()
        try:
            if raw.endswith(b'~>'):
                raw = base64.a85decode(raw[:-2].replace(b'<~', b''))
            out += zlib.decompress(raw)
        except Exception:
            out += raw
    return out


def test_receipt_without_any_assets_still_renders(org_a):
    from fees.pdf_generator import generate_sample_receipt_pdf
    assert generate_sample_receipt_pdf(org_a).startswith(b'%PDF')


# ---- student certificates --------------------------------------------------------------
def issue_certificate(org_a, admin, sig_lines=None, logo=True):
    from student_certificates.models import CertificateTemplate
    section = msection(mgrade(myear(org_a)))
    kid = mstudent(org_a, section)
    tpl = CertificateTemplate.objects.create(
        organization=org_a, name='b', certificate_type='bonafide', number_prefix='B-', include_school_logo=logo,
        body_template='{{student_name}} studies here', include_qr_code=False,
        signature_lines=sig_lines if sig_lines is not None else [{'name': 'Typed Head', 'title': 'Principal'},
                                                                  {'name': 'Teacher T', 'title': 'Class Teacher'}])
    r = admin.post('/certificates/certificates/issue/', {'student_id': str(kid.id), 'template_id': str(tpl.id)},
                   format='json')
    assert r.status_code == 201, r.content
    from student_certificates.models import Certificate
    from student_certificates.pdf_generator import generate_certificate_pdf
    cert_id = r.json()['id']
    # (the download endpoint caches an issued certificate's file; render directly to see current branding)
    return lambda: generate_certificate_pdf(Certificate.objects.get(pk=cert_id))


def test_student_certificate_logo_and_signature(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    render = issue_certificate(org_a, admin)
    base = images(render())
    set_logo(admin)
    with_logo = images(render())
    assert with_logo > base
    add_authority(admin, ['certificate'], name=EVIL)
    full = render()
    assert images(full) > with_logo
    text = _uncompressed(full)
    assert b'Typed Head' not in text and b'Teacher T' in text      # principal line replaced, others kept


def test_student_certificate_logo_flag_off(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    set_logo(admin)
    render = issue_certificate(org_a, admin, logo=False)
    assert images(render()) == 0


def test_student_certificate_without_signature_lines_uses_authority(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    render = issue_certificate(org_a, admin, sig_lines=[])
    base = images(render())
    add_authority(admin, ['certificate'])
    assert images(render()) > base


# ---- compliance TC / CC ----------------------------------------------------------------
@pytest.mark.parametrize('cert_type', ['tc', 'cc'])
def test_compliance_pdf_logo_and_signature(org_a, make_client, cert_type):
    admin = make_client(org_a, 'school_admin')
    year = myear(org_a)
    year.is_current = True
    year.save()
    s = mstudent(org_a, msection(mgrade(year)))
    body = {'cert_type': cert_type, 'student': str(s.id), 'reason': 'Relocation', 'conduct': 'Good'}
    cert = admin.post('/compliance/certificates/', body, format='json').json()
    url = f"/compliance/certificates/{cert['id']}/pdf/"
    base = images(admin.get(url).content)             # QR code is always one image
    set_logo(admin)
    with_logo = images(admin.get(url).content)
    assert with_logo > base
    add_authority(admin, ['certificate'], name=EVIL, designation='Principal & <b>Co')
    full = admin.get(url).content
    assert images(full) > with_logo
    # the blank 'Principal' line is replaced by the authority block
    text = _uncompressed(full)
    assert b'Mrs' in text and b'Principal' in text   # authority name + designation printed
