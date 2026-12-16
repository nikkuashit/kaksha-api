"""Fixtures + image builders for the school identity asset tests."""
import base64
import io

import pytest
from PIL import Image, ImageDraw

from tests.bugfix.conftest import PASSWORD, anon_client, make_client, org_a, org_b  # noqa: F401


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    return tmp_path / 'media'


def png(size=(300, 200), color=(200, 30, 30), mode='RGB'):
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, format='PNG')
    return buf.getvalue()


def png_rgba(size=(100, 100)):
    buf = io.BytesIO()
    Image.new('RGBA', size, (10, 120, 30, 0)).save(buf, format='PNG')
    return buf.getvalue()


def jpeg_with_exif(size=(400, 300)):
    img = Image.new('RGB', size, (20, 80, 200))
    exif = Image.Exif()
    exif[0x010F] = 'SecretCameraMaker'      # Make
    exif[0x0112] = 6                        # Orientation: rotate 90
    exif[0x8298] = 'Copyright Someone'
    buf = io.BytesIO()
    img.save(buf, format='JPEG', exif=exif.tobytes(), icc_profile=b'\x00' * 16)
    return buf.getvalue()


def webp(size=(200, 100)):
    buf = io.BytesIO()
    Image.new('RGB', size, (0, 100, 0)).save(buf, format='WEBP')
    return buf.getvalue()


def signature_png(size=(600, 200), bg=(255, 255, 255)):
    img = Image.new('RGB', size, bg)
    d = ImageDraw.Draw(img)
    d.line([(40, 150), (120, 40), (200, 160), (300, 50), (420, 140), (540, 60)], fill=(10, 10, 60), width=6)
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


def data_url(raw, mime='image/png'):
    return f'data:{mime};base64,' + base64.b64encode(raw).decode()


SVG = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><script>alert(1)</script></svg>'
GIF = b'GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;'
HTML = b'<html><body><script>alert(1)</script></body></html>'


def upload(name, content, ctype='image/png'):
    from django.core.files.uploadedfile import SimpleUploadedFile
    return SimpleUploadedFile(name, content, content_type=ctype)


from tests.groups.conftest import client_for, make_group_user  # noqa: E402,F401


@pytest.fixture
def make_group_user_for(make_group_user):
    """(owner_client, viewer_client) of a new group containing `org`, both acting in `org`."""
    from tenants.models import SchoolGroup

    def _make(org):
        group = SchoolGroup.objects.create(name=f'G {org.slug}', slug=f'g-{org.slug}')
        org.group = group
        org.save()
        return (client_for(make_group_user(group, 'owner'), org.slug),
                client_for(make_group_user(group, 'viewer'), org.slug))
    return _make
