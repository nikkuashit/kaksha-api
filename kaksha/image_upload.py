"""Safe handling of user-uploaded identity images (school logo, cover, signature).

Everything uploaded is treated as hostile. The pipeline is

    bytes -> size cap -> magic bytes -> Pillow header (format + pixel cap)
          -> verify() -> re-open -> decode -> auto-orient -> normalise mode
          -> resize -> RE-ENCODE to a fresh PNG/JPEG

Because the stored file is a brand new encode of the decoded pixels, EXIF, ICC
profiles, text chunks, trailing bytes and polyglot payloads never reach disk.
Only PNG, JPEG and WebP are accepted (no SVG, GIF, HTML, ...). Every rejection
raises ``ImageRejected`` with a message that is safe to return as a 400.

File NAMES are never taken from the user: callers store the returned bytes
under a random UUID name.
"""
import base64
import binascii
import io
import uuid
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_COVER_BYTES = 3 * 1024 * 1024
MAX_INPUT_DIMENSION = 4000          # pixels, either side
MAX_INPUT_PIXELS = 4000 * 4000

LOGO_BOX = (800, 800)
COVER_BOX = (1920, 600)
SIGNATURE_BOX = (600, 200)
SIGNATURE_PADDING = 8
SIGNATURE_WHITE_THRESHOLD = 215     # luminance at/above this counts as paper
SIGNATURE_MIN_INK_PIXELS = 60
SIGNATURE_MIN_INK_FRACTION = 0.0002
SIGNATURE_MAX_INK_FRACTION = 0.6    # a mostly dark picture is not a signature

ALLOWED_FORMATS = ('PNG', 'JPEG', 'WEBP')
DATA_URL_PREFIX = 'data:image/png;base64,'


class ImageRejected(ValueError):
    """The upload is not acceptable; ``str(exc)`` is a user-facing message."""


@dataclass
class ProcessedImage:
    content: bytes
    ext: str            # 'png' | 'jpg'
    content_type: str
    width: int
    height: int

    def random_name(self):
        return f'{uuid.uuid4().hex}.{self.ext}'


# --------------------------------------------------------------------------
# reading / sniffing
# --------------------------------------------------------------------------
def sniff_format(data):
    """Format implied by the leading bytes, or None. Never trusts name/content-type."""
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'PNG'
    if data[:3] == b'\xff\xd8\xff':
        return 'JPEG'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'WEBP'
    return None


def read_upload(uploaded, max_bytes=MAX_UPLOAD_BYTES):
    """Bytes of an uploaded file object, refusing anything over ``max_bytes``."""
    if uploaded is None:
        raise ImageRejected('No file was uploaded.')
    size = getattr(uploaded, 'size', None)
    limit_mb = max_bytes / (1024 * 1024)
    if size is not None and size > max_bytes:
        raise ImageRejected(f'The image is too large. The maximum size is {limit_mb:g} MB.')
    if hasattr(uploaded, 'seek'):
        uploaded.seek(0)
    data = uploaded.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ImageRejected(f'The image is too large. The maximum size is {limit_mb:g} MB.')
    if not data:
        raise ImageRejected('The uploaded file is empty.')
    return data


def decode_data_url(value, max_bytes=MAX_UPLOAD_BYTES):
    """Decode ``data:image/png;base64,...`` after capping the encoded length."""
    if not isinstance(value, str) or not value:
        raise ImageRejected('data_url must be a "data:image/png;base64,..." string.')
    if not value.startswith(DATA_URL_PREFIX):
        raise ImageRejected('data_url must be a PNG image ("data:image/png;base64,...").')
    encoded = value[len(DATA_URL_PREFIX):]
    # Check BEFORE decoding so a huge string never allocates a huge buffer.
    if len(encoded) > (max_bytes * 4) // 3 + 8:
        raise ImageRejected(f'The drawn signature is too large. The maximum size is {max_bytes / (1024 * 1024):g} MB.')
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ImageRejected('data_url is not valid base64.')
    if not data:
        raise ImageRejected('The drawn signature is empty.')
    if len(data) > max_bytes:
        raise ImageRejected(f'The drawn signature is too large. The maximum size is {max_bytes / (1024 * 1024):g} MB.')
    if sniff_format(data) != 'PNG':
        raise ImageRejected('data_url must contain a PNG image.')
    return data


# --------------------------------------------------------------------------
# opening
# --------------------------------------------------------------------------
def open_image(data):
    """Validated, fully decoded, auto-oriented Pillow image. Raises ImageRejected."""
    sniffed = sniff_format(data)
    if sniffed is None:
        raise ImageRejected('Only PNG, JPEG or WebP images are allowed (SVG, GIF and other formats are not accepted).')
    try:
        probe = Image.open(io.BytesIO(data), formats=list(ALLOWED_FORMATS))
        fmt, (width, height) = probe.format, probe.size
        if fmt != sniffed:
            raise ImageRejected('The file contents do not match an allowed image type.')
        if width < 1 or height < 1:
            raise ImageRejected('The image has no pixels.')
        # Header-only check: refuse before any pixel data is decoded.
        if width > MAX_INPUT_DIMENSION or height > MAX_INPUT_DIMENSION or width * height > MAX_INPUT_PIXELS:
            raise ImageRejected(
                f'The image is too large ({width}x{height}). The maximum is '
                f'{MAX_INPUT_DIMENSION}x{MAX_INPUT_DIMENSION} pixels.')
        probe.verify()      # structural check; leaves the object unusable
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data), formats=list(ALLOWED_FORMATS))
            img.seek(0)     # animated PNG/WebP: first frame only
            img.load()
    except ImageRejected:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ImageRejected('The image is too large (decompression limit).')
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError, TypeError, MemoryError):
        raise ImageRejected('The file is not a valid PNG, JPEG or WebP image.')
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    return img


def _has_alpha(img):
    return img.mode in ('RGBA', 'LA', 'PA') or (img.mode == 'P' and 'transparency' in img.info) \
        or (img.mode in ('L', 'RGB') and 'transparency' in img.info)


def _to_rgba(img):
    try:
        return img.convert('RGBA')
    except Exception:
        raise ImageRejected('The image uses an unsupported colour mode.')


def _flatten_on_white(img):
    """RGB copy of img composited on white (alpha or not)."""
    if _has_alpha(img):
        rgba = _to_rgba(img)
        bg = Image.new('RGBA', rgba.size, (255, 255, 255, 255))
        bg.alpha_composite(rgba)
        return bg.convert('RGB')
    try:
        return img.convert('RGB')
    except Exception:
        raise ImageRejected('The image uses an unsupported colour mode.')


def _fit(img, box):
    """Downscale (never upscale) to fit inside box, keeping the aspect ratio."""
    if img.width > box[0] or img.height > box[1]:
        img = img.copy()
        img.thumbnail(box, Image.LANCZOS)
    return img


def _encode(img, fmt, **kwargs):
    buf = io.BytesIO()
    # No exif=, icc_profile= or pnginfo= is passed, so no metadata is written.
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


# --------------------------------------------------------------------------
# processors
# --------------------------------------------------------------------------
def process_logo(data):
    """Logo: PNG, fits 800x800, transparency kept."""
    img = open_image(data)
    img = _to_rgba(img) if _has_alpha(img) else _flatten_on_white(img)
    img = _fit(img, LOGO_BOX)
    return ProcessedImage(_encode(img, 'PNG', optimize=True), 'png', 'image/png', img.width, img.height)


def process_cover(data):
    """Cover / banner: JPEG q85, fits 1920x600, transparency flattened onto white."""
    img = _flatten_on_white(open_image(data))
    img = _fit(img, COVER_BOX)
    return ProcessedImage(_encode(img, 'JPEG', quality=85, optimize=True), 'jpg', 'image/jpeg', img.width, img.height)


def process_signature(data):
    """Signature: grayscale+alpha PNG, paper made transparent, cropped to the ink, fits 600x200.

    Raises ImageRejected for blank or implausible (mostly dark) images.
    """
    img = open_image(data)
    gray = _flatten_on_white(img).convert('L')
    threshold = SIGNATURE_WHITE_THRESHOLD
    span = max(1, threshold // 2)
    lut = [0 if v >= threshold else min(255, (threshold - v) * 255 // span) for v in range(256)]
    alpha = gray.point(lut)

    hist = alpha.histogram()
    ink_pixels = sum(hist[129:])
    area = alpha.width * alpha.height
    min_ink = max(SIGNATURE_MIN_INK_PIXELS, int(area * SIGNATURE_MIN_INK_FRACTION))
    if ink_pixels < min_ink:
        raise ImageRejected('The signature looks blank. Please sign with a darker pen or draw it again.')
    if ink_pixels > area * SIGNATURE_MAX_INK_FRACTION:
        raise ImageRejected('This does not look like a signature. Use dark ink on a light background.')

    bbox = alpha.point(lambda a: 255 if a > 40 else 0).getbbox()
    if bbox is None:
        raise ImageRejected('The signature looks blank. Please sign with a darker pen or draw it again.')
    left, top, right, bottom = bbox
    pad = SIGNATURE_PADDING
    bbox = (max(0, left - pad), max(0, top - pad), min(alpha.width, right + pad), min(alpha.height, bottom + pad))

    out = Image.merge('LA', (gray, alpha)).crop(bbox)
    out = _fit(out, SIGNATURE_BOX)
    return ProcessedImage(_encode(out, 'PNG', optimize=True), 'png', 'image/png', out.width, out.height)
