"""
Receipt verification. A receipt number is guessable (series + date + counter), so a receipt is verified by the number
PLUS a short signed code that only this server can make. The code is derived (HMAC of the number with SECRET_KEY),
so nothing extra is stored and a receipt printed years ago keeps verifying.

    receipt_code(number)  -> 'A1B2C3D4E5F6' (12 characters)
    verify_url(number)    -> '<RECEIPT_VERIFICATION_URL>/<number>/<code>' (what the QR code on the PDF opens)
"""
import hashlib
import hmac
from io import BytesIO

from django.conf import settings

CODE_LENGTH = 12


def receipt_code(number):
    digest = hmac.new(settings.SECRET_KEY.encode(), f'receipt:{number}'.encode(), hashlib.sha256).hexdigest()
    return digest[:CODE_LENGTH].upper()


def code_matches(number, code):
    return hmac.compare_digest(receipt_code(number), str(code or '').strip().upper())


def verify_base():
    explicit = getattr(settings, 'RECEIPT_VERIFICATION_URL', '')
    if explicit:
        return explicit.rstrip('/')
    return getattr(settings, 'CERTIFICATE_VERIFICATION_URL', 'http://localhost:5173/verify').rstrip('/') + '/receipt'


def verify_url(number):
    return f'{verify_base()}/{number}/{receipt_code(number)}'


def qr_png(url, box_size=4):
    """PNG bytes of a QR code for ``url``."""
    import qrcode
    qr = qrcode.QRCode(version=None, box_size=box_size, border=1)
    qr.add_data(url)
    qr.make(fit=True)
    buffer = BytesIO()
    qr.make_image(fill_color='black', back_color='white').save(buffer, format='PNG')
    return buffer.getvalue()


def mask_name(full_name):
    """'Aarav Kumar Sharma' -> 'Aarav K. S.': enough to recognise, not enough to identify a child to a stranger."""
    parts = str(full_name or '').split()
    if not parts:
        return ''
    return ' '.join([parts[0]] + [f'{p[0]}.' for p in parts[1:]])
