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
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from .models import IDCardSettings

DEFAULT_THEME_COLOR = '#1e3a8a'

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
        color = self.id_settings.primary_color or DEFAULT_THEME_COLOR
        try:
            self.theme_color = colors.HexColor(color)
        except Exception:
            self.theme_color = colors.HexColor(DEFAULT_THEME_COLOR)
        self.school_settings = _get_school_settings(organization)
        self.school_name = get_school_name(organization) if organization is not None else "School"
        self.school_logo_path = None
        if self.school_settings and self.school_settings.logo:
            try:
                if os.path.exists(self.school_settings.logo.path):
                    self.school_logo_path = self.school_settings.logo.path
            except Exception:
                self.school_logo_path = None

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
        header_height = 11 * mm
        c.setFillColor(self.theme_color)
        c.rect(x, y + CARD_HEIGHT - header_height, CARD_WIDTH, header_height, stroke=0, fill=1)

        c.setFillColor(colors.white)
        c.setFont('Helvetica-Bold', 9)
        c.drawCentredString(
            x + CARD_WIDTH / 2, y + CARD_HEIGHT - header_height / 2 - 3,
            self.school_name.upper()[:40]
        )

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

        c.setFillColor(colors.black)
        c.setFont('Helvetica-Bold', 8.5)
        c.drawString(text_x, text_y, student.full_name[:26])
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

        c.setFillColor(colors.black)
        c.setFont('Helvetica-Bold', 7.5)
        c.drawString(x + 4 * mm, y + CARD_HEIGHT - 6 * mm, "TERMS & EMERGENCY INFORMATION")

        c.setFont('Helvetica', 6.5)
        text = self.id_settings.back_side_text or ""
        text_obj = c.beginText(x + 4 * mm, y + CARD_HEIGHT - 10 * mm)
        text_obj.setLeading(8)
        max_chars = 58
        for line in text.splitlines() or [""]:
            while len(line) > max_chars:
                text_obj.textLine(line[:max_chars])
                line = line[max_chars:]
            text_obj.textLine(line)
        c.drawText(text_obj)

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

    def generate_single(self, student):
        """Return BytesIO PDF: one card-sized page (front), plus a back page if configured."""
        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=(CARD_WIDTH, CARD_HEIGHT))
        self.draw_card(c, student, 0, 0)
        if self.id_settings.back_side_text or self.id_settings.authority_signature:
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
