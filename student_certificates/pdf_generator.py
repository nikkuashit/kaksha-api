"""
Certificate PDF Generation Utility

Uses ReportLab to generate professional certificate PDFs with:
- School logo and branding
- Student photo
- QR code for verification
- Digital signature placeholder
- Certificate-specific content
"""

import io
import base64
import logging
from datetime import datetime
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import inch, cm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT, TA_JUSTIFY
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, Table, TableStyle, PageBreak
from reportlab.lib import colors
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from django.conf import settings


from kaksha.pdf_text import markup_paragraph, safe_text
from tenants.branding import get_school_name, get_school_location, get_school_display_name

logger = logging.getLogger(__name__)

class CertificatePDFGenerator:
    """
    Generate professional certificate PDFs with branding and verification.
    """

    def __init__(self, certificate):
        """
        Initialize PDF generator for a certificate.

        Args:
            certificate: Certificate model instance
        """
        self.certificate = certificate
        self._organization = getattr(certificate.student, 'organization', None)
        self.template = certificate.template
        self.student = certificate.student
        self.width, self.height = A4
        from kaksha.branding_assets import get_theme
        # Current school theme (default = the original navy, so unset schools look as before).
        self.theme = get_theme(self._organization, default='#1a365d')
        self.styles = getSampleStyleSheet()
        self._setup_custom_styles()

    def _setup_custom_styles(self):
        """Setup custom paragraph styles for certificate"""
        # Certificate Title Style
        self.styles.add(ParagraphStyle(
            name='CertTitle',
            parent=self.styles['Heading1'],
            fontSize=24,
            textColor=self.theme.ink,
            spaceAfter=12,
            alignment=TA_CENTER,
            fontName='Helvetica-Bold'
        ))

        # Certificate Type Style
        self.styles.add(ParagraphStyle(
            name='CertType',
            parent=self.styles['Heading2'],
            fontSize=18,
            textColor=self.theme.ink if self.theme.custom else colors.HexColor('#2d3748'),
            spaceAfter=20,
            alignment=TA_CENTER,
            fontName='Helvetica-Bold'
        ))

        # Body Text Style
        self.styles.add(ParagraphStyle(
            name='CertBody',
            parent=self.styles['Normal'],
            fontSize=11,
            textColor=colors.HexColor('#2d3748'),
            spaceAfter=10,
            alignment=TA_JUSTIFY,
            leading=16
        ))

        # Certificate Number Style
        self.styles.add(ParagraphStyle(
            name='CertNumber',
            parent=self.styles['Normal'],
            fontSize=10,
            textColor=colors.HexColor('#718096'),
            alignment=TA_LEFT,
            fontName='Courier'
        ))

        # Date Style
        self.styles.add(ParagraphStyle(
            name='CertDate',
            parent=self.styles['Normal'],
            fontSize=10,
            textColor=colors.HexColor('#4a5568'),
            alignment=TA_RIGHT
        ))

    def _draw_header(self, canvas, doc):
        """Draw header with school logo and name"""
        canvas.saveState()

        # School name
        canvas.setFont('Helvetica-Bold', 16)
        canvas.setFillColor(self.theme.ink)
        canvas.drawCentredString(self.width / 2, self.height - 1.5 * inch, get_school_name(self._organization))

        canvas.setFont('Helvetica', 10)
        canvas.setFillColor(colors.HexColor('#4a5568'))
        canvas.drawCentredString(self.width / 2, self.height - 1.8 * inch, get_school_location(self._organization))

        # School logo (identity asset), left of the school name
        if getattr(self.template, 'include_school_logo', True):
            from kaksha.branding_assets import get_logo_path
            logo_path = get_logo_path(self._organization)
            if logo_path:
                try:
                    canvas.drawImage(logo_path, 1 * inch, self.height - 1.9 * inch, width=0.8 * inch,
                                     height=0.8 * inch, preserveAspectRatio=True, mask='auto', anchor='sw')
                except Exception:
                    logger.warning("Could not draw school logo on certificate")

        # Page border + header rule in the school colour (only when the school chose one)
        if self.theme.custom:
            canvas.setStrokeColor(self.theme.primary)
            canvas.setLineWidth(2)
            canvas.rect(0.45 * inch, 0.45 * inch, self.width - 0.9 * inch, self.height - 0.9 * inch,
                        stroke=1, fill=0)
            canvas.setLineWidth(0.5)
            canvas.rect(0.55 * inch, 0.55 * inch, self.width - 1.1 * inch, self.height - 1.1 * inch,
                        stroke=1, fill=0)
        # Horizontal line
        canvas.setStrokeColor(self.theme.primary if self.theme.custom else colors.HexColor('#cbd5e0'))
        canvas.setLineWidth(1.5 if self.theme.custom else 1)
        canvas.line(1 * inch, self.height - 2 * inch, self.width - 1 * inch, self.height - 2 * inch)

        canvas.restoreState()

    def _draw_footer(self, canvas, doc):
        """Draw footer with verification info and page number"""
        canvas.saveState()

        # Horizontal line
        canvas.setStrokeColor(self.theme.primary if self.theme.custom else colors.HexColor('#cbd5e0'))
        canvas.setLineWidth(1.5 if self.theme.custom else 1)
        canvas.line(1 * inch, 1.5 * inch, self.width - 1 * inch, 1.5 * inch)

        # Verification text
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.HexColor('#718096'))
        canvas.drawCentredString(
            self.width / 2,
            1.2 * inch,
            f"Verify this certificate at: {self.certificate.get_verification_url()}"
        )

        # Certificate number
        canvas.drawString(1 * inch, 1 * inch, f"Certificate No: {self.certificate.certificate_number}")

        # Issue date
        canvas.drawRightString(
            self.width - 1 * inch,
            1 * inch,
            f"Issued on: {self.certificate.issued_date.strftime('%d %B, %Y')}"
        )

        # Revoked certificates always carry their marking (the issued record itself is untouched).
        if not self.certificate.is_valid:
            canvas.setFillColor(colors.Color(0.8, 0.1, 0.1, alpha=0.25))
            canvas.setFont('Helvetica-Bold', 90)
            canvas.translate(self.width / 2, self.height / 2)
            canvas.rotate(35)
            canvas.drawCentredString(0, 0, 'REVOKED')

        canvas.restoreState()

    def _render_content(self):
        """Render certificate content from template"""
        content_data = self.certificate.content_data
        story = []

        # Certificate Type Header
        cert_type_display = self.template.get_certificate_type_display()
        story.append(Paragraph(cert_type_display, self.styles['CertType']))
        story.append(Spacer(1, 0.3 * inch))

        # Header text (if any)
        if self.template.header_text:
            header = self._interpolate_template(self.template.header_text, content_data)
            story.append(markup_paragraph(header, self.styles['CertBody']))
            story.append(Spacer(1, 0.2 * inch))

        # Body template (main content)
        body = self._interpolate_template(self.template.body_template, content_data)
        story.append(markup_paragraph(body, self.styles['CertBody']))
        story.append(Spacer(1, 0.3 * inch))

        # Student details table
        student_data = [
            ['Student Name:', content_data.get('student_name', '')],
            ['Admission Number:', content_data.get('admission_number', '')],
            ['Date of Birth:', content_data.get('date_of_birth', '')],
            ['Class:', content_data.get('class', '')],
        ]

        # Add parent names if available
        if content_data.get('father_name'):
            student_data.append(["Father's Name:", content_data.get('father_name')])
        if content_data.get('mother_name'):
            student_data.append(["Mother's Name:", content_data.get('mother_name')])

        student_table = Table(student_data, colWidths=[2 * inch, 4 * inch])
        student_table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
            ('FONTNAME', (1, 0), (1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.HexColor('#2d3748')),
            ('ALIGN', (0, 0), (0, -1), 'LEFT'),
            ('ALIGN', (1, 0), (1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ] + ([('BACKGROUND', (0, 0), (0, -1), self.theme.tint),
              ('LINEBELOW', (0, -1), (-1, -1), 1, self.theme.primary)] if self.theme.custom else [])))
        story.append(student_table)
        story.append(Spacer(1, 0.3 * inch))

        # Footer text (if any)
        if self.template.footer_text:
            footer = self._interpolate_template(self.template.footer_text, content_data)
            story.append(markup_paragraph(footer, self.styles['CertBody']))
            story.append(Spacer(1, 0.3 * inch))

        # Signatures. The school's certificate signing authority (if any) replaces the
        # template's principal/head line; other template lines (class teacher, ...) stay.
        from kaksha.branding_assets import authority_block
        sig_lines = list(self.template.signature_lines or [])
        block = authority_block(self._organization, 'certificate', 2.4 * inch)
        if block is not None:
            sig_lines = [sig for sig in sig_lines
                         if not any(k in f"{sig.get('title', '')}".lower()
                                    for k in ('principal', 'head master', 'headmaster', 'head mistress',
                                              'headmistress', 'head of school'))]
        if sig_lines:
            story.append(Spacer(1, 0.5 * inch))
            sig_data = []
            for sig in sig_lines:
                sig_data.append([
                    '',  # Placeholder for signature
                    Paragraph(f"<b>{safe_text(sig.get('name', ''))}</b><br/>{safe_text(sig.get('title', ''))}",
                              self.styles['Normal'])
                ])

            sig_table = Table(sig_data, colWidths=[2 * inch] * len(sig_lines))
            sig_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LINEABOVE', (0, 0), (-1, 0), 0.5, colors.HexColor('#2d3748')),
                ('TOPPADDING', (0, 0), (-1, -1), 5),
            ]))
            story.append(sig_table)
        if block is not None:
            block.hAlign = 'RIGHT'
            story.append(Spacer(1, 0.3 * inch))
            story.append(block)

        # QR Code (if enabled)
        if self.template.include_qr_code and self.certificate.qr_code_image:
            story.append(Spacer(1, 0.3 * inch))
            qr_image = self._get_qr_image()
            if qr_image:
                story.append(qr_image)
                story.append(Paragraph(
                    "<i>Scan to verify</i>",
                    ParagraphStyle('QRCaption', parent=self.styles['Normal'], fontSize=8, alignment=TA_CENTER)
                ))

        return story

    def _interpolate_template(self, template_text, data):
        """Replace template placeholders with actual data"""
        result = template_text

        # Replace placeholders
        replacements = {
            '{{student_name}}': data.get('student_name', ''),
            '{{admission_number}}': data.get('admission_number', ''),
            '{{date_of_birth}}': data.get('date_of_birth', ''),
            '{{gender}}': data.get('gender', ''),
            '{{class}}': data.get('class', ''),
            '{{grade}}': data.get('grade', ''),
            '{{section}}': data.get('section', ''),
            '{{father_name}}': data.get('father_name', ''),
            '{{mother_name}}': data.get('mother_name', ''),
            '{{address}}': data.get('address', ''),
            '{{issued_date}}': data.get('issued_date', ''),
            '{{school_name}}': get_school_display_name(self._organization),
        }

        for placeholder, value in replacements.items():
            result = result.replace(placeholder, safe_text(value))

        return result

    def _get_qr_image(self):
        """Convert base64 QR code to ReportLab Image"""
        try:
            qr_data = base64.b64decode(self.certificate.qr_code_image)
            qr_buffer = io.BytesIO(qr_data)
            img = Image(qr_buffer, width=1.5 * inch, height=1.5 * inch)
            img.hAlign = 'CENTER'
            return img
        except Exception as e:
            logger.warning("Could not load certificate QR code: %s", type(e).__name__)
            return None

    def generate(self):
        """
        Generate PDF and return as bytes.

        Returns:
            bytes: PDF file content
        """
        buffer = io.BytesIO()

        # Create PDF document
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=1 * inch,
            leftMargin=1 * inch,
            topMargin=2.5 * inch,
            bottomMargin=2 * inch,
        )

        # Build PDF
        story = self._render_content()
        doc.build(
            story,
            onFirstPage=self._draw_header,
            onLaterPages=self._draw_header,
            canvasmaker=lambda *args, **kwargs: self._add_footer_canvas(*args, **kwargs)
        )

        # Get PDF bytes
        pdf_bytes = buffer.getvalue()
        buffer.close()

        return pdf_bytes

    def _add_footer_canvas(self, *args, **kwargs):
        """Create canvas with footer"""
        c = canvas.Canvas(*args, **kwargs)
        original_showPage = c.showPage

        def showPage_with_footer():
            self._draw_footer(c, None)
            original_showPage()

        c.showPage = showPage_with_footer
        return c


def generate_certificate_pdf(certificate):
    """
    Helper function to generate PDF for a certificate.

    Args:
        certificate: Certificate model instance

    Returns:
        bytes: PDF file content
    """
    generator = CertificatePDFGenerator(certificate)
    return generator.generate()


def certificate_render_token(certificate):
    """Cache key of the CURRENT look of a certificate: school logo/authorities/theme + validity.

    Only presentation is keyed. Certificate content (number, student, dates, text, QR) is frozen
    on the record and never part of the key."""
    from kaksha.branding_assets import branding_version
    org = getattr(certificate.student, 'organization', None)
    return f"{branding_version(org)}{'' if certificate.is_valid else 'x'}"


def _cached_token(name):
    import re
    m = re.search(r'_b([0-9a-f]{10}x?)(?:_[A-Za-z0-9]+)?\.pdf$', name or '')
    return m.group(1) if m else None


def get_current_pdf(certificate, request=None):
    """PDF bytes of an issued certificate in the school's CURRENT branding.

    The rendered file is cached under `<number>_b<token>.pdf`. When the token no longer matches
    (new logo, signature authority, theme colour, or revocation) the PDF is re-rendered into a NEW
    file; the old file is removed only after the new one is saved. The certificate's content is
    never modified: only the `pdf_file` pointer (a cache) is updated, via update_fields.
    Returns (bytes, rerendered: bool). Raises on render failure (the old file stays).
    """
    import os
    from django.core.files.base import ContentFile
    from django.utils.text import get_valid_filename

    token = certificate_render_token(certificate)
    current = certificate.pdf_file.name if certificate.pdf_file else ''
    if current and _cached_token(current) == token:
        try:
            with certificate.pdf_file.storage.open(current, 'rb') as fh:
                return fh.read(), False
        except Exception:
            logger.warning('Cached certificate PDF unreadable, re-rendering')
    pdf_bytes = generate_certificate_pdf(certificate)
    had_previous = bool(current)
    old_name, storage = current, certificate.pdf_file.storage
    base = get_valid_filename(certificate.certificate_number) or str(certificate.pk)
    # Keep the token inside the field's max_length (a truncated name would lose it and re-render forever)
    field = type(certificate)._meta.get_field('pdf_file')
    room = field.max_length - len(field.upload_to.replace('%Y', '0000').replace('%m', '00')) - len(f'_b{token}.pdf') - 10
    base = base[:max(room, 8)]
    certificate.pdf_file.save(f'{base}_b{token}.pdf', ContentFile(pdf_bytes), save=False)
    # Only the cache pointer is written; updated_at and all issued content stay as issued.
    type(certificate).objects.filter(pk=certificate.pk).update(pdf_file=certificate.pdf_file.name)
    if old_name and old_name != certificate.pdf_file.name:
        try:
            storage.delete(old_name)
        except Exception:
            logger.warning('Could not remove superseded certificate PDF')
    if had_previous:
        try:
            from tenants.audit import record_audit
            record_audit(request, getattr(certificate.student, 'organization', None),
                         'certificate_rerendered', certificate, extra={'count': 1})
        except Exception:
            logger.warning('Could not audit certificate re-render')
    return pdf_bytes, had_previous
