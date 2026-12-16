"""
Student ID Card PDF Generation

Uses reportlab (canvas API, for pixel-precise placement) + qrcode to draw
standard CR80-sized (86mm x 54mm) student ID cards. A single card is
rendered on its own card-sized page; bulk generation lays multiple cards
out in a grid across A4 sheets for print-and-cut.

Theming: school name/logo comes from academics.SchoolSettings, header/accent
color comes from config.ThemeConfig (single auto theme - no per-card
template picker), matching the same approach used for report cards in
reports/pdf_generator.py.
"""
import io
import os

import qrcode
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from .models import IDCardSettings

DEFAULT_THEME_COLOR = '#1e3a8a'
HEADER_HEIGHT = 11 * mm

# Standard CR80 card size
CARD_WIDTH = 86 * mm
CARD_HEIGHT = 54 * mm

# A4 bulk sheet grid layout (2 columns x 4 rows = 8 cards per page)
PAGE_WIDTH, PAGE_HEIGHT = A4
GRID_COLS = 2
GRID_ROWS = 4
MARGIN_X = 12 * mm
MARGIN_Y = 12 * mm
GAP_X = 8 * mm
GAP_Y = 6 * mm


def _get_school_settings(organization):
    """This school's SchoolSettings (never another school's)."""
    try:
        from academics.models import SchoolSettings
        if organization is None:
            return None
        return SchoolSettings.all_objects.filter(organization=organization).first()
    except Exception:
        return None


def _make_qr_image_reader(data):
    """Generate a QR code for `data` and return it as a reportlab ImageReader."""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")

    buffer = io.BytesIO()
    img.save(buffer, format='PNG')
    buffer.seek(0)
    return ImageReader(buffer)


class IDCardPDFGenerator:
    """Draws student ID cards using reportlab's canvas API."""

    def __init__(self, organization=None):
        """`organization` is the school the cards are for; branding and card
        settings are read for that school only."""
        from tenants.branding import get_school_name
        self.organization = organization
        self.id_settings = IDCardSettings.get_solo(organization)
        # School theme colour (identity settings) wins; else the card-specific colour; else navy.
        from kaksha.branding_assets import get_theme, pick_authority
        legacy = (self.id_settings.primary_color or DEFAULT_THEME_COLOR).strip()
        try:
            colors.HexColor(legacy)
            if len(legacy) != 7:
                raise ValueError
        except Exception:
            legacy = DEFAULT_THEME_COLOR
        self.theme = get_theme(organization, default=legacy)
        self.theme_color = self.theme.primary
        try:
            self.authority = pick_authority(organization, 'id_card')
        except Exception:
            self.authority = None
        self.school_settings = _get_school_settings(organization)
        self.school_name = get_school_name(organization) if organization is not None else "School"
        self.school_logo_path = None
        if self.school_settings and self.school_settings.logo:
            try:
                if os.path.exists(self.school_settings.logo.path):
                    self.school_logo_path = self.school_settings.logo.path
            except Exception:
                self.school_logo_path = None
        self._logo_size = None       # (w, h) px of the logo, when it can be drawn
        self._logo_has_alpha = False
        self._load_logo()

    def _load_logo(self):
        if not self.school_logo_path:
            return
        try:
            from PIL import Image as PILImage
            with PILImage.open(self.school_logo_path) as im:
                self._logo_size = im.size
                self._logo_has_alpha = im.convert('RGBA').getchannel('A').getextrema()[0] < 255
        except Exception:
            self.school_logo_path = None
            self._logo_size = None

    def _get_student_photo_path(self, student):
        try:
            photo = student.get_current_photo()
            if photo and photo.image and os.path.exists(photo.image.path):
                return photo.image.path
        except Exception:
            pass
        return None

    @staticmethod
    def _active_card_number(student):
        try:
            from .models import IDCard
            return IDCard.all_objects.filter(
                student=student, status__in=IDCard.ACTIVE_STATUSES
            ).values_list('card_number', flat=True).first()
        except Exception:
            return None

    def draw_card(self, c, student, x, y):
        """Draw one front-side card with its bottom-left corner at (x, y)."""
        # Card border
        c.setStrokeColor(colors.HexColor('#cbd5e0'))
        c.setLineWidth(0.75)
        c.rect(x, y, CARD_WIDTH, CARD_HEIGHT, stroke=1, fill=0)

        # Header bar
        header_height = HEADER_HEIGHT
        c.setFillColor(self.theme_color)
        c.rect(x, y + CARD_HEIGHT - header_height, CARD_WIDTH, header_height, stroke=0, fill=1)
        self._draw_header_content(c, x, y, header_height)

        # Photo box
        photo_w, photo_h = 20 * mm, 24 * mm
        photo_x = x + 4 * mm
        photo_y = y + CARD_HEIGHT - header_height - photo_h - 3 * mm
        photo_path = self._get_student_photo_path(student)
        c.setStrokeColor(colors.HexColor('#cbd5e0'))
        c.rect(photo_x, photo_y, photo_w, photo_h, stroke=1, fill=0)
        if photo_path:
            try:
                c.drawImage(
                    photo_path, photo_x, photo_y, width=photo_w, height=photo_h,
                    preserveAspectRatio=True, anchor='c', mask='auto'
                )
            except Exception:
                self._draw_photo_placeholder(c, student, photo_x, photo_y, photo_w, photo_h)
        else:
            self._draw_photo_placeholder(c, student, photo_x, photo_y, photo_w, photo_h)

        # Student details (right of photo)
        text_x = photo_x + photo_w + 4 * mm
        text_y = photo_y + photo_h - 4 * mm
        line_height = 4.6 * mm

        c.setFillColor(self.theme.ink if self.theme.custom else colors.black)
        c.setFont('Helvetica-Bold', 8.5)
        c.drawString(text_x, text_y, student.full_name[:26])
        c.setFillColor(colors.black)
        text_y -= line_height

        section_name = student.current_section.full_name if student.current_section else 'N/A'
        fields = [
            f"Class: {section_name}",
            f"Roll No: {student.roll_number or 'N/A'}",
            f"Adm No: {student.admission_number}",
            f"Blood Group: {student.blood_group or 'N/A'}",
            f"DOB: {student.date_of_birth.strftime('%d-%m-%Y')}",
        ]
        c.setFont('Helvetica', 7)
        for field in fields:
            c.drawString(text_x, text_y, field[:32])
            text_y -= line_height

        # QR code (bottom-right)
        qr_size = 13 * mm
        qr_x = x + CARD_WIDTH - qr_size - 4 * mm
        qr_y = y + 3 * mm
        try:
            qr_reader = _make_qr_image_reader(student.admission_number)
            c.drawImage(qr_reader, qr_x, qr_y, width=qr_size, height=qr_size)
        except Exception:
            pass

        # Card number (bottom-left, above validity text) when a card record exists
        card_number = self._active_card_number(student)
        if card_number:
            c.setFont('Helvetica', 6)
            c.setFillColor(colors.HexColor('#4a5568'))
            c.drawString(x + 4 * mm, y + 7 * mm, f"Card No: {card_number}")

        # Validity text (bottom-left)
        if self.id_settings.validity_text:
            c.setFont('Helvetica-Oblique', 6)
            c.setFillColor(colors.HexColor('#4a5568'))
            c.drawString(x + 4 * mm, y + 3 * mm, self.id_settings.validity_text[:40])

        # Accent strip along the bottom edge in the school colour (only when the school chose one)
        if self.theme.custom:
            c.setFillColor(self.theme.primary)
            c.rect(x, y, CARD_WIDTH, 1.2 * mm, stroke=0, fill=1)

    @staticmethod
    def _ellipsize(text, font, size, max_w):
        if stringWidth(text, font, size) <= max_w:
            return text
        while len(text) > 1 and stringWidth(text + '...', font, size) > max_w:
            text = text[:-1]
        return text.rstrip() + '...'

    def _draw_header_content(self, c, x, y, header_height):
        """School logo (left, optional) and school name inside the header band.

        With no logo the name is centred on the whole card exactly as before. With a logo the name
        is centred in the space to its right, shrunk (then wrapped to two lines) so it never runs
        under the logo or off the card."""
        band_y = y + CARD_HEIGHT - header_height
        left = 3 * mm
        if self.school_logo_path and self._logo_size:
            box = header_height - 2.4 * mm
            lw, lh = self._logo_size
            scale = min(box / lw, box / lh)
            dw, dh = lw * scale, lh * scale
            bx = x + 2 * mm
            by = band_y + (header_height - box) / 2
            try:
                if self._logo_has_alpha and self.theme.foreground_hex == '#ffffff':
                    # dark band + transparent logo: white rounded patch keeps dark artwork visible
                    pad = 0.5 * mm
                    c.setFillColor(colors.white)
                    c.roundRect(bx + (box - dw) / 2 - pad, by + (box - dh) / 2 - pad, dw + 2 * pad, dh + 2 * pad,
                                1.2 * mm, stroke=0, fill=1)
                c.drawImage(self.school_logo_path, bx, by, width=box, height=box,
                            preserveAspectRatio=True, anchor='c', mask='auto')
                left = 2 * mm + box + 2.5 * mm
            except Exception:
                left = 3 * mm
        right = 3 * mm
        has_logo = left > 3 * mm
        if has_logo:
            area_x0, area_x1 = x + left, x + CARD_WIDTH - right
        else:
            area_x0, area_x1 = x + 4 * mm, x + CARD_WIDTH - 4 * mm
        max_w = area_x1 - area_x0
        name = (self.school_name or '').upper()
        font = 'Helvetica-Bold'
        size = 9.0
        while size > 7 and stringWidth(name, font, size) > max_w:
            size -= 0.5
        lines = [name]
        if stringWidth(name, font, size) > max_w:
            lines = simpleSplit(name, font, size, max_w) or [name]
            if len(lines) > 2:
                lines = [lines[0], ' '.join(lines[1:])]
            lines = [self._ellipsize(line, font, size, max_w) for line in lines]
        c.setFillColor(self.theme.foreground)
        c.setFont(font, size)
        cx = (area_x0 + area_x1) / 2 if has_logo else x + CARD_WIDTH / 2
        if len(lines) == 1:
            c.drawCentredString(cx, y + CARD_HEIGHT - header_height / 2 - 3, lines[0])
        else:
            lead = size + 1
            top = y + CARD_HEIGHT - header_height / 2 + lead / 2 - size * 0.35
            for i, line in enumerate(lines):
                c.drawCentredString(cx, top - i * lead, line)

    def _draw_photo_placeholder(self, c, student, x, y, w, h):
        """Draw a simple initials placeholder when no approved photo exists."""
        c.setFillColor(colors.HexColor('#e2e8f0'))
        c.rect(x, y, w, h, stroke=0, fill=1)
        initials = (student.first_name[:1] + student.last_name[:1]).upper()
        c.setFillColor(colors.HexColor('#718096'))
        c.setFont('Helvetica-Bold', 16)
        c.drawCentredString(x + w / 2, y + h / 2 - 5, initials)

    def draw_back(self, c, student, x, y):
        """Draw the back side of a card (rules/emergency text + signature)."""
        c.setStrokeColor(colors.HexColor('#cbd5e0'))
        c.setLineWidth(0.75)
        c.rect(x, y, CARD_WIDTH, CARD_HEIGHT, stroke=1, fill=0)

        # Header: a slim band in the school colour when the school chose one, else plain text as before
        if self.theme.custom:
            band_h = 8 * mm
            c.setFillColor(self.theme.primary)
            c.rect(x, y + CARD_HEIGHT - band_h, CARD_WIDTH, band_h, stroke=0, fill=1)
            c.setFillColor(self.theme.foreground)
        else:
            c.setFillColor(colors.black)
        c.setFont('Helvetica-Bold', 7.5)
        c.drawString(x + 4 * mm, y + CARD_HEIGHT - 6 * mm, "TERMS & EMERGENCY INFORMATION")

        # The signature block sits bottom-right (up to 16 mm high with an authority); the text above it
        # is cut off before it could touch the block.
        sig_top = 16 * mm if self.authority is not None else 14 * mm
        c.setFillColor(colors.black)
        c.setFont('Helvetica', 6.5)
        text = self.id_settings.back_side_text or ""
        text_top = CARD_HEIGHT - (11.5 if self.theme.custom else 10) * mm
        text_obj = c.beginText(x + 4 * mm, y + text_top)
        text_obj.setLeading(8)
        max_chars = 58
        baseline = text_top                       # height of the next line above the card bottom
        floor = sig_top + 2 * mm
        out_of_room = False
        for line in text.splitlines() or [""]:
            while not out_of_room:
                chunk, line = line[:max_chars], line[max_chars:]
                if baseline < floor:
                    out_of_room = True
                    break
                text_obj.textLine(chunk)
                baseline -= 8
                if not line:
                    break
        c.drawText(text_obj)

        if self.authority is not None:
            self._draw_authority_signature(c, x, y)
            return

        sig_path = None
        if self.id_settings.authority_signature:
            try:
                if os.path.exists(self.id_settings.authority_signature.path):
                    sig_path = self.id_settings.authority_signature.path
            except Exception:
                sig_path = None

        sig_w, sig_h = 24 * mm, 8 * mm
        sig_x = x + CARD_WIDTH - sig_w - 4 * mm
        sig_y = y + 6 * mm
        if sig_path:
            try:
                c.drawImage(sig_path, sig_x, sig_y, width=sig_w, height=sig_h, preserveAspectRatio=True, anchor='c', mask='auto')
            except Exception:
                pass
        c.setFont('Helvetica', 6)
        c.drawCentredString(sig_x + sig_w / 2, sig_y - 3, "Authority Signature")

    def _draw_signature_image(self, c, cx, bottom, max_w, max_h):
        """Authority signature (transparent PNG) fitted in the box, bottom-centred on `cx`."""
        sig = self.authority.signature if self.authority is not None else None
        if not sig:
            return
        try:
            import io as _io
            from PIL import Image as PILImage
            if not os.path.exists(sig.path):
                return
            with PILImage.open(sig.path) as im:
                rgba = im.convert('RGBA')
            buf = _io.BytesIO()
            rgba.save(buf, format='PNG')
            buf.seek(0)
            scale = min(max_w / rgba.width, max_h / rgba.height)
            dw, dh = rgba.width * scale, rgba.height * scale
            c.drawImage(ImageReader(buf), cx - dw / 2, bottom, width=dw, height=dh, mask='auto')
        except Exception:
            pass

    def _draw_authority_signature(self, c, x, y):
        """Signature image, rule, name and designation of the school's 'id_card' authority
        (bottom-right footer of the back)."""
        from kaksha.pdf_text import safe_text
        w = 30 * mm
        cx = x + CARD_WIDTH - 4 * mm - w / 2
        self._draw_signature_image(c, cx, y + 9.5 * mm, w, 6.5 * mm)
        c.setStrokeColor(colors.HexColor('#4a5568'))
        c.setLineWidth(0.5)
        c.line(cx - w / 2, y + 9 * mm, cx + w / 2, y + 9 * mm)
        c.setFillColor(colors.black)
        name = self._ellipsize(safe_text(self.authority.name), 'Helvetica-Bold', 6, w)
        c.setFont('Helvetica-Bold', 6)
        c.drawCentredString(cx, y + 6 * mm, name)
        if self.authority.designation:
            c.setFont('Helvetica', 5.5)
            c.drawCentredString(cx, y + 3.5 * mm, self._ellipsize(safe_text(self.authority.designation),
                                                                   'Helvetica', 5.5, w))

    def generate_single(self, student):
        """Return BytesIO PDF: one card-sized page (front), plus a back page if configured."""
        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=(CARD_WIDTH, CARD_HEIGHT))
        self.draw_card(c, student, 0, 0)
        if (self.id_settings.back_side_text or self.id_settings.authority_signature
                or self.authority is not None):
            c.showPage()
            c.setPageSize((CARD_WIDTH, CARD_HEIGHT))
            self.draw_back(c, student, 0, 0)
        c.save()
        buffer.seek(0)
        return buffer

    def generate_bulk(self, students):
        """Return BytesIO PDF: all students' cards laid out in a grid on A4 sheets."""
        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=A4)

        per_page = GRID_COLS * GRID_ROWS
        for index, student in enumerate(students):
            position_in_page = index % per_page
            if index > 0 and position_in_page == 0:
                c.showPage()

            col = position_in_page % GRID_COLS
            row = position_in_page // GRID_COLS

            x = MARGIN_X + col * (CARD_WIDTH + GAP_X)
            # Rows fill top-down
            top_y = PAGE_HEIGHT - MARGIN_Y - CARD_HEIGHT
            y = top_y - row * (CARD_HEIGHT + GAP_Y)

            self.draw_card(c, student, x, y)

        c.save()
        buffer.seek(0)
        return buffer
