import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from student_leave.models import StudentLeaveRequest
from tests.student_leave.conftest import URL, body

pytestmark = pytest.mark.django_db


def png_bytes():
    buf = io.BytesIO()
    Image.new('RGB', (4, 4), 'red').save(buf, 'PNG')
    return buf.getvalue()


def post(client, school, f, **kw):
    data = body(school.student, **kw)
    data['attachment'] = f
    return client.post(URL, data, format='multipart')


@pytest.fixture
def p(school):
    return school.guardian().client


def test_png_and_pdf_accepted_and_signed(p, school):
    r = post(p, school, SimpleUploadedFile('note.png', png_bytes(), 'image/png'), frm=1)
    assert r.status_code == 201, r.content
    j = r.json()
    assert '/files/' in j['attachment_url'] and j['attachment_name'].endswith('.png')
    assert 'note' not in j['attachment_name']          # the client's name is never used
    r2 = post(p, school, SimpleUploadedFile('note.pdf', b'%PDF-1.4\n%x', 'application/pdf'), frm=5)
    assert r2.status_code == 201 and r2.json()['attachment_url']
    # the signed URL actually serves the file
    assert p.get(j['attachment_url']).status_code == 200


def test_no_attachment_is_null(p, school):
    r = p.post(URL, body(school.student), format='json')
    assert r.json()['attachment_url'] is None and r.json()['attachment_name'] == ''


@pytest.mark.parametrize('name,content', [
    ('x.exe', b'MZ\x00\x00'), ('x.svg', b'<svg/>'), ('x.html', b'<html>'), ('x.docx', b'PK\x03\x04'),
    ('x.png', b'<html>not a png</html>'), ('x.pdf', png_bytes()), ('x.jpg', png_bytes()), ('x', png_bytes()),
])
def test_bad_files_rejected(p, school, name, content):
    r = post(p, school, SimpleUploadedFile(name, content), frm=1)
    assert r.status_code == 400 and 'attachment' in str(r.json())
    assert StudentLeaveRequest.all_objects.count() == 0


def test_too_big_rejected(p, school):
    big = b'%PDF-1.4\n' + b'0' * (5 * 1024 * 1024 + 1)
    assert post(p, school, SimpleUploadedFile('big.pdf', big), frm=1).status_code == 400


def test_attachment_url_is_school_bound(p, school, school_b):
    j = post(p, school, SimpleUploadedFile('n.png', png_bytes()), frm=1).json()
    # a logged-in user of another school presenting the link is refused
    assert school_b.admin.get(j['attachment_url']).status_code == 403
