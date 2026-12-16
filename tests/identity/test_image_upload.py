"""kaksha/image_upload.py: validation, re-encoding, metadata stripping."""
import io

import pytest
from PIL import Image

from kaksha import image_upload as iu

from .conftest import GIF, HTML, SVG, data_url, jpeg_with_exif, png, png_rgba, signature_png, webp


def img_of(processed):
    return Image.open(io.BytesIO(processed.content))


def test_logo_png_keeps_transparency_and_fits_box():
    out = iu.process_logo(png_rgba((1600, 1200)))
    im = img_of(out)
    assert im.format == 'PNG' and im.mode == 'RGBA'
    assert max(im.size) <= 800 and im.size == (800, 600)
    assert im.getpixel((10, 10))[3] == 0


def test_logo_never_upscaled_and_opaque_becomes_rgb():
    im = img_of(iu.process_logo(png((100, 50))))
    assert im.size == (100, 50) and im.mode == 'RGB'


def test_logo_accepts_webp_and_jpeg():
    assert img_of(iu.process_logo(webp())).format == 'PNG'
    assert img_of(iu.process_logo(jpeg_with_exif())).format == 'PNG'


def test_exif_and_icc_stripped_and_oriented():
    raw = jpeg_with_exif((400, 300))
    src = Image.open(io.BytesIO(raw))
    assert src.getexif().get(0x010F) == 'SecretCameraMaker' and src.info.get('icc_profile')
    out = iu.process_cover(raw)
    im = img_of(out)
    assert im.format == 'JPEG'
    assert not im.getexif() and 'icc_profile' not in im.info and 'exif' not in im.info
    assert b'SecretCameraMaker' not in out.content and b'Copyright' not in out.content
    assert im.size == (300, 400)   # orientation 6 applied (rotated), then the file carries no tag


def test_logo_png_text_chunks_stripped():
    from PIL import PngImagePlugin
    meta = PngImagePlugin.PngInfo()
    meta.add_text('Author', 'LeakyAuthor')
    buf = io.BytesIO()
    Image.new('RGB', (20, 20), 'red').save(buf, format='PNG', pnginfo=meta)
    assert b'LeakyAuthor' in buf.getvalue()
    assert b'LeakyAuthor' not in iu.process_logo(buf.getvalue()).content


def test_trailing_polyglot_payload_dropped():
    raw = png() + b'<script>alert(1)</script>PK\x03\x04'
    out = iu.process_logo(raw)
    assert b'<script>' not in out.content and b'PK\x03\x04' not in out.content


def test_cover_fits_1920x600_jpeg_flattens_alpha():
    im = img_of(iu.process_cover(png_rgba((3000, 1000))))
    assert im.format == 'JPEG' and im.mode == 'RGB' and im.size[0] <= 1920 and im.size[1] <= 600


@pytest.mark.parametrize('payload', [SVG, GIF, HTML, b'', b'\x89PNG\r\n\x1a\nnot really', b'RIFF0000WEBPjunk'])
def test_rejects_non_images(payload):
    with pytest.raises(iu.ImageRejected):
        iu.process_logo(payload)


def test_rejects_html_with_png_extension_even_if_prefixed_wrongly():
    with pytest.raises(iu.ImageRejected):
        iu.process_logo(b'\x89PNG\r\n\x1a\n' + HTML)


def test_rejects_too_many_pixels_header_only():
    big = io.BytesIO()
    Image.new('1', (4001, 10), 1).save(big, format='PNG')
    with pytest.raises(iu.ImageRejected, match='too large'):
        iu.process_logo(big.getvalue())


def test_rejects_decompression_bomb():
    buf = io.BytesIO()
    Image.new('L', (4000, 4000), 255).save(buf, format='PNG')   # tiny file, 16M pixels... allowed size
    assert len(buf.getvalue()) < iu.MAX_UPLOAD_BYTES
    iu.process_logo(buf.getvalue())                              # exactly at the limit: ok
    huge = io.BytesIO()
    Image.new('1', (20000, 20000), 1).save(huge, format='PNG')    # ~400M pixels, a few KB
    assert len(huge.getvalue()) < iu.MAX_UPLOAD_BYTES
    with pytest.raises(iu.ImageRejected, match='too large'):
        iu.process_cover(huge.getvalue())


def test_read_upload_size_limits():
    from django.core.files.uploadedfile import SimpleUploadedFile
    f = SimpleUploadedFile('a.png', b'x' * (iu.MAX_UPLOAD_BYTES + 1))
    with pytest.raises(iu.ImageRejected, match='too large'):
        iu.read_upload(f)
    assert iu.read_upload(f, iu.MAX_COVER_BYTES)
    with pytest.raises(iu.ImageRejected):
        iu.read_upload(SimpleUploadedFile('a.png', b''))


def test_signature_transparent_cropped_and_small():
    out = iu.process_signature(signature_png((1200, 800)))
    im = img_of(out)
    assert im.mode == 'LA' and im.format == 'PNG'
    assert im.size[0] <= 600 and im.size[1] <= 200
    assert im.getpixel((0, 0))[1] == 0           # padding corner is transparent paper
    assert im.getchannel('A').getextrema() == (0, 255)


def test_signature_on_transparent_background_ok():
    from PIL import ImageDraw
    img = Image.new('RGBA', (400, 150), (0, 0, 0, 0))
    ImageDraw.Draw(img).line([(20, 100), (200, 30), (380, 110)], fill=(0, 0, 0, 255), width=5)
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    assert img_of(iu.process_signature(buf.getvalue())).mode == 'LA'


def test_blank_signature_rejected():
    with pytest.raises(iu.ImageRejected, match='blank'):
        iu.process_signature(png((600, 200), (255, 255, 255)))


def test_speck_signature_rejected():
    from PIL import ImageDraw
    img = Image.new('RGB', (600, 200), 'white')
    ImageDraw.Draw(img).point((10, 10), fill='black')
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    with pytest.raises(iu.ImageRejected, match='blank'):
        iu.process_signature(buf.getvalue())


def test_solid_dark_image_is_not_a_signature():
    with pytest.raises(iu.ImageRejected, match='signature'):
        iu.process_signature(png((300, 100), (0, 0, 0)))


def test_data_url_valid_and_errors():
    raw = signature_png()
    assert iu.decode_data_url(data_url(raw)) == raw
    for bad in ['', None, 123, 'data:image/png;base64,@@@notbase64@@@', 'data:image/jpeg;base64,AAAA',
                'data:text/html;base64,PGh0bWw+', data_url(HTML), data_url(b'')[:-1]]:
        with pytest.raises(iu.ImageRejected):
            iu.decode_data_url(bad)


def test_data_url_huge_rejected_before_decoding(monkeypatch):
    import base64 as b64
    called = []
    monkeypatch.setattr(b64, 'b64decode', lambda *a, **k: called.append(1))
    with pytest.raises(iu.ImageRejected, match='too large'):
        iu.decode_data_url('data:image/png;base64,' + 'A' * (iu.MAX_UPLOAD_BYTES * 2))
    assert not called


def test_random_name_is_uuid():
    name = iu.process_logo(png()).random_name()
    stem, ext = name.rsplit('.', 1)
    assert ext == 'png' and len(stem) == 32
