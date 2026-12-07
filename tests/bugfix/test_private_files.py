"""Private files behind signed, short-lived, school-scoped URLs (kaksha/private_files.py)."""
import re
import time
from unittest import mock

import pytest
from django.core import signing
from django.core.cache import cache
from django.test import RequestFactory
from rest_framework import serializers
from rest_framework.test import APIClient

from kaksha import private_files as pf
from student_certificates.models import Certificate
from visitors.models import Visitor
from workflows.models import RequestAttachment
from academics.models import StudentPhoto

PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 64


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    cache.clear()
    return tmp_path


def put(media, name, data=PNG):
    p = media / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return name


def req(org=None):
    r = RequestFactory().get('/x/', HTTP_HOST='testserver')
    r.organization = org
    return r


def url_path(url):
    return re.sub(r'^https?://[^/]+', '', url)


class FakeFile:
    def __init__(self, name):
        self.name = name

    def __bool__(self):
        return True


def test_token_signs_and_downloads_same_bytes(media, org_a):
    put(media, 'students/photos/a.png')
    url = pf.sign_file_url(req(org_a), FakeFile('students/photos/a.png'))
    assert url.startswith('http://testserver/files/') and url.endswith('/a.png')
    r = APIClient().get(url_path(url))
    assert r.status_code == 200
    assert b''.join(r.streaming_content) == PNG
    assert r['Content-Type'] == 'image/png'
    assert r['Content-Disposition'].startswith('inline')
    assert r['X-Content-Type-Options'] == 'nosniff'
    assert r['Cache-Control'] == 'private, max-age=300'


def test_pdf_inline_other_attachment(media, org_a):
    put(media, 'certificates/c.pdf', b'%PDF-1.4')
    put(media, 'requests/x.docx', b'zz')
    for name, disp in (('certificates/c.pdf', 'inline'), ('requests/x.docx', 'attachment')):
        r = APIClient().get(url_path(pf.sign_file_url(req(org_a), FakeFile(name))))
        assert r['Content-Disposition'].startswith(disp)


def test_expired_token_403(media, org_a, settings):
    put(media, 'a/b.png')
    url = url_path(pf.sign_file_url(req(org_a), FakeFile('a/b.png')))
    settings.PRIVATE_FILE_URL_TTL_SECONDS = 1
    with mock.patch('django.core.signing.time.time', return_value=time.time() + 5):
        assert APIClient().get(url).status_code == 403


def test_tampered_and_garbage_token_403(media, org_a):
    put(media, 'a/b.png')
    url = url_path(pf.sign_file_url(req(org_a), FakeFile('a/b.png')))
    parts = url.split('/')
    parts[2] = parts[2][:-3] + ('AAA' if not parts[2].endswith('AAA') else 'BBB')
    assert APIClient().get('/'.join(parts)).status_code == 403
    assert APIClient().get('/files/garbage/x.png').status_code == 403


def test_token_signed_with_other_salt_rejected(media):
    put(media, 'a/b.png')
    tok = signing.dumps({'p': 'a/b.png', 'o': None}, salt='other')
    assert APIClient().get(f'/files/{tok}/b.png').status_code == 403


def test_other_school_bearer_with_school_a_token_403(media, org_a, org_b, make_client):
    put(media, 'a/b.png')
    url = url_path(pf.sign_file_url(req(org_a), FakeFile('a/b.png')))
    other = make_client(org_b, 'school_admin')
    assert other.get(url).status_code == 403
    same = make_client(org_a, 'school_staff')
    assert same.get(url).status_code == 200
    # token alone (no Authorization header) is a bearer capability
    assert APIClient().get(url).status_code == 200


@pytest.mark.parametrize('evil', ['../../etc/passwd', '..%2f..%2fetc/passwd', '/etc/passwd', 'a/../../x'])
def test_path_traversal_never_serves(media, org_a, evil):
    (media.parent / 'secret.txt').write_text('top secret')
    tok = pf.make_token(evil, org_a.id)
    r = APIClient().get(f'/files/{tok}/x.txt')
    assert r.status_code in (400, 403, 404)
    assert pf.resolve_inside_media('../secret.txt') is None


def test_missing_file_404(media, org_a):
    url = url_path(pf.sign_file_url(req(org_a), FakeFile('nope/none.png')))
    assert APIClient().get(url).status_code == 404


def test_public_prefix_stays_public(media, org_a):
    put(media, 'schools/logos/l.png')
    assert pf.sign_file_url(req(org_a), FakeFile('schools/logos/l.png')) == 'http://testserver/media/schools/logos/l.png'
    r = APIClient().get('/media/schools/logos/l.png')
    assert r.status_code == 200 and r['X-Content-Type-Options'] == 'nosniff'


def test_media_url_never_exposes_private(media, settings):
    settings.DEBUG = False
    put(media, 'students/photos/a.png')
    put(media, 'visitors/id_proofs/p.png')
    assert APIClient().get('/media/students/photos/a.png').status_code == 404
    assert APIClient().get('/media/visitors/id_proofs/p.png').status_code == 404
    assert APIClient().get('/media/schools/logos/missing.png').status_code == 404


def test_missing_media_prefix_helpers():
    assert pf.is_public_path('branding/x.png') and pf.is_public_path('public/y.png')
    assert not pf.is_public_path('health/2026/01/x.pdf')
    assert not pf.is_public_path('students/photos/branding/x.png')


def _repr(model_cls, field, instance):
    class S(serializers.ModelSerializer):
        class Meta:
            model = model_cls
            fields = [field]
    return S(instance, context={'request': req(None)}).data[field]


def test_global_mapping_returns_signed_urls_for_private_models():
    cases = [
        (StudentPhoto(image='students/photos/2026/01/s.jpg'), 'image'),
        (Visitor(id_proof_document='visitors/id_proofs/2026/01/id.png'), 'id_proof_document'),
        (Certificate(pdf_file='certificates/pdf/2026/01/c.pdf'), 'pdf_file'),
        (RequestAttachment(file='requests/attachments/w.pdf'), 'file'),
    ]
    for inst, field in cases:
        out = _repr(type(inst), field, inst)
        assert '/files/' in out and '/media/' not in out, (field, out)
    assert _repr(Visitor, 'photo', Visitor()) is None


def test_new_filefield_with_health_prefix_is_private():
    assert not pf.is_public_path('health/2026/12/doc.pdf')
    assert '/files/' in pf.sign_file_url(None, FakeFile('health/2026/12/doc.pdf'))


def test_private_upload_path_is_unguessable():
    f = pf.private_upload_path('health')
    a, b = f(None, 'Scan.PDF'), f(None, 'Scan.PDF')
    assert a != b and re.fullmatch(r'health/\d{4}/\d{2}/[0-9a-f]{32}\.pdf', a)


def test_thumbnail_page_does_not_trip_ratelimit(media, org_a):
    put(media, 'a/b.png')
    url = url_path(pf.sign_file_url(req(org_a), FakeFile('a/b.png')))
    c = APIClient()
    assert all(c.get(url).status_code == 200 for _ in range(100))


def test_ratelimit_trips_when_abused(media, org_a, settings):
    settings.PRIVATE_FILE_RATE = '3/min'
    put(media, 'a/b.png')
    url = url_path(pf.sign_file_url(req(org_a), FakeFile('a/b.png')))
    codes = [APIClient().get(url).status_code for _ in range(5)]
    assert codes[:3] == [200] * 3 and 429 in codes
