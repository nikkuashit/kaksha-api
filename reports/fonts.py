"""
Devanagari font lookup for PDFs with Hindi labels.

ReportLab only embeds fonts we register ourselves. We look (in order) at:
  1. the KAKSHA_DEVANAGARI_FONT env var / setting (a .ttf or .ttc path),
  2. fonts bundled under <repo>/assets/fonts/,
  3. well-known system locations (Noto / Lohit / Mukta on Linux, macOS, Windows).
If nothing usable is found ``get_devanagari_font()`` returns None and callers
fall back to English-only labels, so PDF generation never fails because of it.

Note: ReportLab does not do complex-script shaping, so some conjuncts/matras
may render in an unshaped form. Labels are kept to simple words for that reason.
"""
import logging
import os
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

FONT_NAME = 'KakshaDevanagari'
_cache = {'checked': False, 'name': None}

_CANDIDATES = [
    '/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf',
    '/usr/share/fonts/truetype/noto/NotoSerifDevanagari-Regular.ttf',
    '/usr/share/fonts/noto/NotoSansDevanagari-Regular.ttf',
    '/usr/share/fonts/truetype/lohit-devanagari/Lohit-Devanagari.ttf',
    '/usr/share/fonts/truetype/fonts-deva-extra/Sarai.ttf',
    '/usr/share/fonts/truetype/mukta/Mukta-Regular.ttf',
    '/System/Library/Fonts/Supplemental/DevanagariMT.ttc',
    '/System/Library/Fonts/Supplemental/Devanagari Sangam MN.ttc',
    '/System/Library/Fonts/MuktaMahee.ttc',
    'C:/Windows/Fonts/mangal.ttf',
    'C:/Windows/Fonts/Nirmala.ttf',
]


def _candidate_paths():
    configured = os.environ.get('KAKSHA_DEVANAGARI_FONT') or getattr(settings, 'KAKSHA_DEVANAGARI_FONT', '')
    if configured:
        yield configured
    bundled = Path(settings.BASE_DIR) / 'assets' / 'fonts'
    if bundled.is_dir():
        for pattern in ('*Devanagari*.ttf', '*Devanagari*.otf', '*.ttf'):
            yield from (str(p) for p in sorted(bundled.glob(pattern)))
    yield from _CANDIDATES


def get_devanagari_font():
    """Register and return the Devanagari font name, or None when unavailable."""
    if _cache['checked']:
        return _cache['name']
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    _cache['checked'] = True
    for path in _candidate_paths():
        if not path or not os.path.isfile(path) or path.lower().endswith('.otf'):
            continue
        try:
            pdfmetrics.registerFont(TTFont(FONT_NAME, path))
            _cache['name'] = FONT_NAME
            return FONT_NAME
        except Exception:  # unreadable / CFF-flavoured / wrong collection index
            logger.info('Devanagari font %s is not usable, trying next', path)
    logger.warning('No Devanagari font found; Hindi labels will be omitted from PDFs')
    return None


def reset_cache():
    """For tests."""
    _cache['checked'] = False
    _cache['name'] = None
