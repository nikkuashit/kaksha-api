"""Theme colour in every PDF, and issued certificates following the CURRENT branding."""
from datetime import date
from decimal import Decimal

import pytest

from fees.models import FeePayment
from kaksha import branding_assets as ba
from reports.models import ReportCard, ReportCardTemplate
from reports.pdf_generator import ReportCardPDFGenerator
from tests.bugfix.money_helpers import make_fee
from tests.bugfix.money_helpers import make_grade as mgrade, make_section as msection, make_student as mstudent
from tests.bugfix.money_helpers import make_year as myear

from .conftest import signature_png, upload
from .pdfutil import content, rg
from .test_pdf_integration import add_authority, card, images, set_logo
from .test_theme_color import patch

pytestmark = pytest.mark.django_db
RED = '#b91c1c'


def set_theme(admin, color):
    r = patch(admin, {'theme_color': color})
    assert r.status_code == 200, r.content


# ---- get_theme --------------------------------------------------------------------------------
def test_get_theme_default_and_custom(org_a, org_b, make_client):
    t = ba.get_theme(org_a)
    assert not t.custom and t.primary_hex == '#1e3a8a' and t.foreground_hex == '#ffffff'
    assert ba.get_theme(org_a, default='#1a365d').primary_hex == '#1a365d'
    assert ba.get_theme(org_a, default='garbage').primary_hex == '#1e3a8a'
    assert ba.get_theme(None).primary_hex == '#1e3a8a'
    set_theme(make_client(org_a, 'school_admin'), '#fde047')
    t = ba.get_theme(org_a)
    assert t.custom and t.primary_hex == '#fde047' and t.foreground_hex == '#0f172a'
    assert t.tint_hex != t.primary_hex and t.dark_hex != t.primary_hex
    assert t.primary.hexval() == '0xfde047' and t.foreground.hexval() == '0x0f172a'
    assert ba.get_theme(org_b).primary_hex == '#1e3a8a'            # other school unaffected
    assert ba.get_theme(org_a.pk).custom                           # accepts a pk too


def test_branding_version_changes_with_theme(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    v0 = ba.branding_version(org_a)
    set_theme(admin, RED)
    v1 = ba.branding_version(org_a)
    set_theme(admin, '#0f766e')
    v2 = ba.branding_version(org_a)
    set_theme(admin, None)
    assert len({v0, v1, v2}) == 3 and ba.branding_version(org_a) != v1
    assert len(v0) == 10                                           # compact: goes into file names


# ---- fee receipts -----------------------------------------------------------------------------
def receipt(org):
    from fees.pdf_generator import generate_receipt_pdf
    fee = make_fee(org)
    pay = FeePayment.objects.create(student_fee=fee, amount=Decimal('10'), payment_date=date.today())
    return lambda: generate_receipt_pdf(pay)


def test_receipt_uses_theme(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    gen = receipt(org_a)
    default = gen()
    assert rg(RED) not in content(default)
    set_theme(admin, RED)
    themed = gen()
    text = content(themed)
    assert rg(RED) in text                                         # header band / table rule
    assert rg('#ffffff') in text                                   # white text on the dark band
    assert themed != default
    set_theme(admin, '#fde047')
    assert rg('#0f172a') in content(gen())                         # light theme: dark text on the band
    set_theme(admin, None)
    assert rg(RED) not in content(gen())                           # reset: default look again


# ---- report cards -----------------------------------------------------------------------------
@pytest.mark.parametrize('board,lang', [('generic', 'en'), ('cbse', 'en'), ('icse', 'en_hi')])
def test_report_card_uses_theme(org_a, make_client, board, lang):
    admin = make_client(org_a, 'school_admin')
    rc, tpl = card(org_a)
    default = ReportCardPDFGenerator(rc, tpl, board, lang).generate().read()
    assert rg(RED) not in content(default)
    set_theme(admin, RED)
    themed = ReportCardPDFGenerator(rc, tpl, board, lang).generate().read()
    text = content(themed)
    assert rg(RED) in text and themed != default
    set_theme(admin, '#fde047')
    assert rg('#0f172a') in content(ReportCardPDFGenerator(rc, tpl, board, lang).generate().read())


def test_report_card_default_unchanged_by_other_school_theme(org_a, org_b, make_client):
    rc, tpl = card(org_a)
    before = content(ReportCardPDFGenerator(rc, tpl, 'generic', 'en').generate().read())
    set_theme(make_client(org_b, 'school_admin'), RED)
    assert content(ReportCardPDFGenerator(rc, tpl, 'generic', 'en').generate().read()) == before


def test_report_card_download_cache_invalidated_by_theme(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    rc, _ = card(org_a)
    url = f'/reports/report-cards/{rc.id}/download/'
    r1 = admin.get(url)
    rc.refresh_from_db()
    name1 = rc.pdf_file.name
    assert admin.get(url).content == r1.content
    set_theme(admin, RED)
    r2 = admin.get(url)
    rc.refresh_from_db()
    assert rc.pdf_file.name != name1 and rc.pdf_file.name.endswith('_generic_en.pdf')
    assert r2.content != r1.content and rg(RED) in content(r2.content)
    assert admin.get(url).content == r2.content                    # cached again
    set_theme(admin, '#0f766e')
    r3 = admin.get(url)
    assert rg('#0f766e') in content(r3.content) and rg(RED) not in content(r3.content)


# ---- TC / CC ------------------------------------------------------------------------------------
@pytest.mark.parametrize('cert_type', ['tc', 'cc'])
def test_compliance_pdf_uses_theme(org_a, make_client, cert_type):
    admin = make_client(org_a, 'school_admin')
    year = myear(org_a)
    year.is_current = True
    year.save()
    s = mstudent(org_a, msection(mgrade(year)))
    cert = admin.post('/compliance/certificates/', {'cert_type': cert_type, 'student': str(s.id),
                                                    'reason': 'Relocation', 'conduct': 'Good'},
                      format='json').json()
    url = f"/compliance/certificates/{cert['id']}/pdf/"
    default = admin.get(url).content
    assert rg(RED, 'RG') not in content(default)
    set_theme(admin, RED)
    themed = admin.get(url).content
    text = content(themed)
    assert rg(RED, 'RG') in text and themed != default             # border + rule
    if cert_type == 'tc':
        assert rg(ba.get_theme(org_a).tint_hex) in text            # label column tint
    assert rg(RED) in text                                         # school name / title ink
    assert admin.post(f"/compliance/certificates/{cert['id']}/cancel/", {'reason': 'wrong'},
                      format='json').status_code == 200
    assert b'CANCELLED' in content(admin.get(url).content)         # marking kept


# ---- student certificates ------------------------------------------------------------------------
def issue(org, admin, **kw):
    from student_certificates.models import Certificate, CertificateTemplate
    section = msection(mgrade(myear(org)))
    kid = mstudent(org, section)
    tpl = CertificateTemplate.objects.create(
        organization=org, name='b', certificate_type='bonafide', number_prefix='B-', include_school_logo=True,
        body_template='{{student_name}} studies here', include_qr_code=True,
        signature_lines=[{'name': 'Typed Head', 'title': 'Principal'}, {'name': 'Teacher T', 'title': 'Class Teacher'}])
    r = admin.post('/certificates/certificates/issue/', {'student_id': str(kid.id), 'template_id': str(tpl.id)},
                   format='json')
    assert r.status_code == 201, r.content
    return Certificate.objects.get(pk=r.json()['id'])


def download(admin, cert):
    r = admin.get(f'/certificates/certificates/{cert.pk}/download/')
    assert r.status_code == 200, r.content
    assert r['Content-Type'] == 'application/pdf'
    return r.content


def frozen(cert):
    cert.refresh_from_db()
    return (cert.certificate_number, cert.verification_code, cert.qr_code_image, cert.rendered_content,
            cert.content_data, cert.issued_date, cert.valid_until, cert.is_valid, cert.updated_at, cert.created_at,
            cert.student_id, cert.template_id)


def audit_count(org):
    from tenants.models import AuditLog
    return AuditLog.objects.filter(organization=org, action='certificate_rerendered').count()


def test_certificate_theme_in_pdf(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    cert = issue(org_a, admin)
    default = download(admin, cert)
    assert rg(RED, 'RG') not in content(default)
    set_theme(admin, RED)
    themed = download(admin, cert)
    text = content(themed)
    assert rg(RED, 'RG') in text and rg(RED) in text and themed != default


def test_issued_certificate_follows_current_branding(org_a, make_client, anon_client):
    admin = make_client(org_a, 'school_admin')
    cert = issue(org_a, admin)
    before = frozen(cert)
    storage = cert.pdf_file.storage

    d1 = download(admin, cert)
    cert.refresh_from_db()
    name1 = cert.pdf_file.name
    assert '_b' in name1 and audit_count(org_a) == 0               # first render is not a re-render
    assert download(admin, cert) == d1                             # cached while nothing changed
    cert.refresh_from_db()
    assert cert.pdf_file.name == name1 and audit_count(org_a) == 0

    # logo
    set_logo(admin)
    d2 = download(admin, cert)
    cert.refresh_from_db()
    name2 = cert.pdf_file.name
    assert name2 != name1 and images(d2) > images(d1)
    assert not storage.exists(name1) and storage.exists(name2)     # old file replaced only after the new one exists
    assert audit_count(org_a) == 1

    # signature authority
    a = add_authority(admin, ['certificate'], name='Mrs Rao', designation='Principal')
    d3 = download(admin, cert)
    cert.refresh_from_db()
    name3 = cert.pdf_file.name
    assert name3 != name2 and images(d3) > images(d2) and b'Typed Head' not in content(d3)
    assert audit_count(org_a) == 2

    # theme
    set_theme(admin, RED)
    d4 = download(admin, cert)
    cert.refresh_from_db()
    name4 = cert.pdf_file.name
    assert name4 != name3 and rg(RED, 'RG') in content(d4) and audit_count(org_a) == 3
    assert download(admin, cert) == d4 and audit_count(org_a) == 3

    # authority removed -> back to the template's own signature line
    admin.delete(f"/tenants/authorities/{a['id']}/")
    d5 = download(admin, cert)
    assert b'Typed Head' in content(d5) and images(d5) < images(d4)
    assert audit_count(org_a) == 4

    # the issued record is exactly as issued
    assert frozen(cert) == before
    from tenants.models import AuditLog
    row = AuditLog.objects.filter(action='certificate_rerendered').first()
    assert row.changes['extra'] == {'count': 1} and row.object_id == str(cert.pk)

    # verification output does not depend on branding
    v1 = anon_client.get(f'/certificates/verify/{cert.verification_code}/').json()
    set_theme(admin, '#0f766e')
    set_logo(admin)
    assert anon_client.get(f'/certificates/verify/{cert.verification_code}/').json() == v1


def test_rerender_failure_keeps_old_file(org_a, make_client, monkeypatch):
    admin = make_client(org_a, 'school_admin')
    cert = issue(org_a, admin)
    d1 = download(admin, cert)
    cert.refresh_from_db()
    name1 = cert.pdf_file.name
    set_theme(admin, RED)
    import student_certificates.pdf_generator as pg
    monkeypatch.setattr(pg, 'generate_certificate_pdf', lambda c: (_ for _ in ()).throw(RuntimeError('boom')))
    r = admin.get(f'/certificates/certificates/{cert.pk}/download/')
    assert r.status_code == 500
    cert.refresh_from_db()
    assert cert.pdf_file.name == name1 and cert.pdf_file.storage.exists(name1)
    assert audit_count(org_a) == 0


def test_legacy_cached_file_is_replaced(org_a, make_client):
    """A file cached before versioning (plain '<number>.pdf') is rendered afresh once."""
    from django.core.files.base import ContentFile
    from student_certificates.models import Certificate
    admin = make_client(org_a, 'school_admin')
    cert = issue(org_a, admin)
    cert.pdf_file.save('legacy.pdf', ContentFile(b'%PDF-old'), save=True)
    old = cert.pdf_file.name
    d = download(admin, cert)
    assert d != b'%PDF-old' and d.startswith(b'%PDF')
    cert = Certificate.objects.get(pk=cert.pk)
    assert cert.pdf_file.name != old and not cert.pdf_file.storage.exists(old)


def test_revoked_certificate_keeps_marking_through_rerender(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    cert = issue(org_a, admin)
    assert b'REVOKED' not in content(download(admin, cert))
    r = admin.post(f'/certificates/certificates/{cert.pk}/revoke/', {'reason': 'Issued in error'}, format='json')
    assert r.status_code == 200, r.content
    d = download(admin, cert)
    assert b'REVOKED' in content(d)
    set_theme(admin, RED)
    d2 = download(admin, cert)
    assert b'REVOKED' in content(d2) and rg(RED, 'RG') in content(d2)
    cert.refresh_from_db()
    assert cert.is_valid is False and cert.revocation_reason == 'Issued in error'


def test_other_school_branding_never_leaks_into_certificate(org_a, org_b, make_client):
    admin_a = make_client(org_a, 'school_admin')
    cert = issue(org_a, admin_a)
    d1 = download(admin_a, cert)
    admin_b = make_client(org_b, 'school_admin')
    set_theme(admin_b, RED)
    set_logo(admin_b)
    add_authority(admin_b, ['certificate'])
    assert download(admin_a, cert) == d1
    cert.refresh_from_db()
    assert audit_count(org_a) == 0
