"""
One place to stamp a diagonal, translucent watermark ("DRAFT") on ANY finished PDF.

Report cards, ID cards, certificates and receipts are built by different generators (platypus and raw canvas, some
cached on disk). Rather than touching each of them, the view stamps the finished bytes: ``apply(pdf_bytes, wm)``
overlays one stamp page per page, at that page's own size. The original is never changed (the cached copy stays
clean), so a watermarked download never leaks into the stored file.

The text is capped at 60 characters. Hindi text uses the Devanagari font when the server has one; otherwise it falls
back to DRAFT instead of printing boxes. ``pypdf`` is pure Python (no compiled parts).
"""
import io
import re

DEFAULT_TEXT = 'DRAFT'
MAX_TEXT = 60
_NON_LATIN = re.compile(r'[^\x20-\x7e]')
_TRUTHY = ('1', 'true', 'yes', 'on')


def clean(raw):
    """{enabled, text} -> {'enabled': True, 'text': ...} or {} (off). Never raises; bad text is trimmed or defaulted."""
    if not isinstance(raw, dict) or raw.get('enabled') not in (True, 1, '1', 'true', 'True'):
        return {}
    text = ' '.join(str(raw.get('text') or '').split())[:MAX_TEXT] or DEFAULT_TEXT
    return {'enabled': True, 'text': text}


def requested(request):
    """The watermark a request asks for: JSON body ``watermark: {enabled, text}`` or ``?watermark=1&watermark_text=``."""
    data = getattr(request, 'data', None)
    raw = data.get('watermark') if hasattr(data, 'get') else None
    if isinstance(raw, dict):
        return clean(raw)
    params = getattr(request, 'query_params', {})
    flag = str(params.get('watermark', raw if isinstance(raw, str) else '')).lower()
    if flag in _TRUTHY:
        return clean({'enabled': True, 'text': params.get('watermark_text', '')})
    return {}


def _font_for(text):
    """(font name, text) that can really be drawn: Helvetica for plain text, Devanagari for Hindi, else the default."""
    if not _NON_LATIN.search(text):
        return 'Helvetica-Bold', text
    from reports.fonts import get_devanagari_font
    name = get_devanagari_font()
    return (name, text) if name else ('Helvetica-Bold', DEFAULT_TEXT)


def draw(canvas, width, height, text, size=None):
    """Draw the diagonal stamp on a reportlab canvas page of the given size (font size fits the text unless given)."""
    from reportlab.lib import colors
    font, text = _font_for(text)
    size = size or max(24, min(72, int(width / max(6, len(text)) * 1.4)))
    canvas.saveState()
    canvas.setFillColor(colors.Color(0.5, 0.5, 0.5, alpha=0.18))
    canvas.setFont(font, size)
    canvas.translate(width / 2, height / 2)
    canvas.rotate(30)
    canvas.drawCentredString(0, 0, text)
    canvas.restoreState()


def _stamp_page(width, height, text):
    from pypdf import PdfReader
    from reportlab.pdfgen import canvas as rl_canvas
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=(width, height))
    draw(c, width, height, text)
    c.showPage()
    c.save()
    buf.seek(0)
    return PdfReader(buf).pages[0]


def apply(pdf_bytes, watermark):
    """The same PDF with the stamp on every page. Returns the input unchanged when the watermark is off or the file
    cannot be read (a stamping problem must never turn a download into an error)."""
    if not watermark or not watermark.get('enabled') or not pdf_bytes:
        return pdf_bytes
    try:
        from pypdf import PdfReader, PdfWriter
        reader = PdfReader(io.BytesIO(pdf_bytes))
        writer = PdfWriter()
        stamps = {}
        for page in reader.pages:
            w, h = float(page.mediabox.width), float(page.mediabox.height)
            if (w, h) not in stamps:
                stamps[(w, h)] = _stamp_page(w, h, watermark['text'])
            writer.add_page(page).merge_page(stamps[(w, h)])
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()
    except Exception:
        import logging
        logging.getLogger('kaksha.pdf').exception('watermark could not be applied')
        return pdf_bytes
