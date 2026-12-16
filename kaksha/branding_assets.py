"""School identity assets for PDFs: logo + signature block, theme colours and a cache version.

Every helper degrades gracefully: with no logo / authority / readable file it
returns None (or the plain blank signature line), so a document never fails
because of branding.
"""
import io
import logging
import hashlib

from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import Image, Paragraph, Spacer, Table, TableStyle

from kaksha import theme_color as tc
from kaksha.pdf_text import safe_text

logger = logging.getLogger(__name__)

BLANK_LINE = '_________________'


def _org_id(org):
    return getattr(org, 'pk', org)


def _identity_logo_field(org):
    from academics.models import SchoolSettings
    ss = SchoolSettings.all_objects.filter(organization_id=_org_id(org)).first() if org else None
    return ss.logo if ss is not None and ss.logo else None


def _fit_image(source, max_w, max_h):
    """reportlab Image scaled proportionally to fit the box (never upscaled)."""
    from PIL import Image as PILImage
    with PILImage.open(source) as im:
        w, h = im.size
        # Re-encode to RGBA PNG so every mode (LA, P, ...) keeps its transparency in the PDF.
        rgba = im.convert('RGBA')
    buf = io.BytesIO()
    rgba.save(buf, format='PNG')
    buf.seek(0)
    scale = min(max_w / w, max_h / h)
    return Image(buf, width=w * scale, height=h * scale)


def get_logo_path(org):
    """Filesystem path of the school logo (identity logo), or None."""
    try:
        field = _identity_logo_field(org)
        if field is None:
            return None
        import os
        return field.path if os.path.exists(field.path) else None
    except Exception:
        return None


def get_logo_image(org, max_w, max_h):
    """Proportional reportlab Image of the school logo fitting max_w x max_h points, or None."""
    path = get_logo_path(org)
    if not path:
        return None
    try:
        return _fit_image(path, max_w, max_h)
    except Exception:
        logger.warning('Could not load school logo for PDF')
        return None


def pick_authority(org, use):
    """Default active authority for `use`, else first active authority with that use, else None."""
    from tenants.models import SchoolAuthority
    if org is None:
        return None
    rows = list(SchoolAuthority.all_objects.filter(organization_id=_org_id(org), is_active=True)
                .order_by('created_at'))
    rows = [a for a in rows if use in (a.uses or [])]
    for a in rows:
        if use in (a.default_uses or []):
            return a
    return rows[0] if rows else None


def get_signature_image(authority, max_w, max_h):
    if authority is None or not authority.signature:
        return None
    try:
        import os
        if not os.path.exists(authority.signature.path):
            return None
        return _fit_image(authority.signature.path, max_w, max_h)
    except Exception:
        logger.warning('Could not load signature image for PDF')
        return None


def _text_style(font_size=9):
    return ParagraphStyle('sigText', fontName='Helvetica', fontSize=font_size, leading=font_size + 2, alignment=1)


def _signature_top(authority, width):
    """Signature image sitting on a rule line (image bottom-aligned, line under it)."""
    img = get_signature_image(authority, width * 0.9, 0.55 * inch)
    t = Table([[img if img is not None else Spacer(1, 0.45 * inch)]], colWidths=[width])
    t.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
        ('LINEBELOW', (0, 0), (0, 0), 0.6, colors.HexColor('#2d3748')),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
    ]))
    return t


def _signature_bottom(authority, font_size=9):
    return Paragraph(f'<b>{safe_text(authority.name)}</b>'
                     + (f'<br/>{safe_text(authority.designation)}' if authority.designation else ''),
                     _text_style(font_size))


def signature_block_for(authority, width, font_size=9):
    """Flowable: signature image, rule line, name and designation of `authority`."""
    t = Table([[_signature_top(authority, width)], [_signature_bottom(authority, font_size)]], colWidths=[width])
    t.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                           ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                           ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 2)]))
    return t


def authority_parts(org, use, width):
    """(top, bottom) flowables for table layouts that put the rule in one row and the caption in the
    next (so it lines up with blank signature lines of other columns), or None. Never raises."""
    try:
        authority = pick_authority(org, use)
        if authority is None:
            return None
        return _signature_top(authority, width), _signature_bottom(authority)
    except Exception:
        logger.warning('Could not build signature block', exc_info=True)
        return None


def authority_block(org, use, width):
    """Signature block of the authority for `use`, or None when the school has none (never raises)."""
    try:
        authority = pick_authority(org, use)
        return signature_block_for(authority, width) if authority is not None else None
    except Exception:
        logger.warning('Could not build signature block', exc_info=True)
        return None


def get_signature_block(org, use, width, fallback_label=''):
    """Signature flowable for `use` from the school's authority, or the blank signature line.

    Never raises. `fallback_label` is printed under the blank line (e.g. 'Principal').
    """
    block = authority_block(org, use, width)
    if block is not None:
        return block
    style = ParagraphStyle('sigBlank', fontName='Helvetica', fontSize=9, alignment=1)
    rows = [[BLANK_LINE]] + ([[Paragraph(f'<b>{safe_text(fallback_label)}</b>', style)]] if fallback_label else [])
    t = Table(rows, colWidths=[width])
    t.setStyle(TableStyle([('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('TOPPADDING', (0, 0), (-1, 0), 20)]))
    return t


class Theme:
    """School brand colours for PDFs. Hex strings in `*_hex`, reportlab colours as properties.

    primary    the brand colour (bands, table header rows, rules)
    foreground text colour to put ON primary (white or near-black, whichever reads better)
    tint       very light version (table stripes, soft backgrounds)
    dark       darker shade (secondary headings, accents)
    ink        primary when readable as text on white paper, else a darker shade of it
    custom     True when the school chose its own colour
    """

    def __init__(self, primary_hex, custom=False):
        self.custom = custom
        self.primary_hex = primary_hex
        self.foreground_hex = tc.best_foreground(primary_hex)
        self.tint_hex = tc.tint(primary_hex, 0.92)
        self.dark_hex = tc.shade(primary_hex, 0.35)
        self.ink_hex = tc.ink_on_white(primary_hex)

    def _c(self, hex_value):
        return colors.HexColor(hex_value)

    primary = property(lambda self: self._c(self.primary_hex))
    foreground = property(lambda self: self._c(self.foreground_hex))
    tint = property(lambda self: self._c(self.tint_hex))
    dark = property(lambda self: self._c(self.dark_hex))
    ink = property(lambda self: self._c(self.ink_hex))

    def __repr__(self):
        return f'Theme({self.primary_hex}, custom={self.custom})'


def get_theme(org, default=tc.DEFAULT_THEME_HEX):
    """The school's Theme. `default` (a '#RRGGBB') is used when the school chose no colour, so each
    document keeps its previous look until a school opts in. Never raises."""
    chosen = None
    try:
        from tenants.models import OrganizationBranding
        if org is not None:
            chosen = OrganizationBranding.objects.filter(organization_id=_org_id(org)) \
                .values_list('theme_color', flat=True).first()
            chosen = tc.validate_theme_color(chosen) if chosen else None
    except Exception:
        chosen = None
    if chosen:
        return Theme(chosen, custom=True)
    try:
        tc.hex_to_rgb(default)
    except Exception:
        default = tc.DEFAULT_THEME_HEX
    return Theme(default.lower(), custom=False)


def branding_version(org):
    """Short string that changes whenever the logo or any authority/signature changes.

    Used in cached-PDF keys so a new logo/signature invalidates old copies.
    """
    try:
        from academics.models import SchoolSettings
        from tenants.models import OrganizationBranding, SchoolAuthority
        oid = _org_id(org)
        stamps = []
        ss = SchoolSettings.all_objects.filter(organization_id=oid).first()
        if ss is not None:
            stamps.append(ss.updated_at)
        br = OrganizationBranding.objects.filter(organization_id=oid).first()
        if br is not None and br.logo_updated_at:
            stamps.append(br.logo_updated_at)
        auth = SchoolAuthority.all_objects.filter(organization_id=oid).order_by('-updated_at').first()
        if auth is not None:
            stamps.append(auth.updated_at)
        count = SchoolAuthority.all_objects.filter(organization_id=oid).count()
        stamps = [s for s in stamps if s]
        newest = max(stamps) if stamps else None
        # Compact (10 hex chars: it goes into stored file names, which are length limited).
        # The theme colour is part of the version.
        theme = (br.theme_color or '') if br is not None else ''
        raw = f'{newest.timestamp() if newest else 0:.6f}|{count}|{theme}'
        return hashlib.blake2s(raw.encode(), digest_size=5).hexdigest()
    except Exception:
        return '0' * 10
