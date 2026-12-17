"""
Fee receipt PDF (ReportLab platypus, same conventions as the other PDFs:
school name from tenants.branding, logo from academics.SchoolSettings, accent
colour from config.ThemeConfig). Each receipt carries a QR code and a short code
that open the public check page (see fees/verification.py).
"""
import os
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

DEFAULT_COLOR = '#1e3a8a'

from .verification import qr_png, receipt_code, verify_url  # noqa: E402


def _theme_color():
    """Legacy (pre school-theme) accent: the global ThemeConfig colour, else the default navy."""
    try:
        from config.models import ThemeConfig
        theme = ThemeConfig.objects.first()
        if theme and theme.primary_color:
            return colors.HexColor(theme.primary_color)
    except Exception:
        pass
    return colors.HexColor(DEFAULT_COLOR)


def _legacy_hex():
    try:
        from config.models import ThemeConfig
        theme = ThemeConfig.objects.first()
        if theme and theme.primary_color and len(theme.primary_color) == 7:
            return theme.primary_color
    except Exception:
        pass
    return DEFAULT_COLOR


def _logo_path(organization):
    try:
        from academics.models import SchoolSettings
        s = SchoolSettings.all_objects.filter(organization=organization).first()
        if s and s.logo and os.path.exists(s.logo.path):
            return s.logo.path
    except Exception:
        pass
    return None


def _template_for(organization):
    try:
        from .models_heads import ReceiptTemplate
        if organization is None:
            return None
        return ReceiptTemplate.all_objects.filter(organization=organization).first()
    except Exception:
        return None


def _receipt_context(payment):
    """Plain dict of everything the receipt shows (so a sample can be rendered without a payment)."""
    student_fee = payment.student_fee
    student = student_fee.student
    structure = student_fee.fee_structure if student_fee.fee_structure_id else None
    section = getattr(student, 'current_section', None)
    head = getattr(structure, 'fee_head', None) if structure else None
    late_fee = student_fee.late_fee_amount
    gross = payment.amount
    net, tax = head.split_tax(gross) if head else (gross, 0)
    return {
        'receipt_number': payment.receipt_number,
        'date': payment.payment_date,
        'student': student.full_name,
        'admission_number': student.admission_number,
        'grade_section': section.full_name if section else (structure.grade.name if structure else ''),
        'fee_type': structure.fee_type.name if structure and structure.fee_type_id else '',
        'head_name': head.name if head else '',
        'gst_percent': head.gst_percent if head else 0,
        'net': net, 'tax': tax,
        'amount': gross,
        'discount': student_fee.discount,
        'method': payment.get_payment_method_display(),
        'transaction_id': payment.transaction_id,
        'late_fee': late_fee,
        'balance': student_fee.amount_due,
        'remarks': payment.remarks,
        'verify_url': verify_url(payment.receipt_number),
        'verify_code': receipt_code(payment.receipt_number),
    }


def sample_context():
    from datetime import date
    from decimal import Decimal
    return {
        'receipt_number': 'RCP-SAMPLE-0001', 'date': date.today(), 'student': 'Aarav Sharma',
        'admission_number': 'ADM-0001', 'grade_section': 'Class 5-A', 'fee_type': 'Tuition',
        'head_name': 'Tuition', 'gst_percent': Decimal('0'), 'net': Decimal('4500.00'),
        'tax': Decimal('0.00'), 'amount': Decimal('4500.00'), 'discount': Decimal('500.00'),
        'method': 'UPI', 'transaction_id': 'UPI123456', 'late_fee': Decimal('0'),
        'balance': Decimal('0.00'), 'remarks': '',
        'verify_url': verify_url('SAMPLE-0001'), 'verify_code': receipt_code('SAMPLE-0001'),   # layout only
    }


def render_receipt(ctx, organization, template=None):
    """Render a receipt context to PDF bytes using the school's ReceiptTemplate (if any)."""
    from kaksha.pdf_text import safe_para, safe_text
    from tenants.branding import get_school_name

    from kaksha.branding_assets import get_theme
    theme = get_theme(organization, default=_legacy_hex())   # school colour, else the previous accent
    color = theme.ink if theme.custom else _theme_color()
    styles = getSampleStyleSheet()
    title = ParagraphStyle('RTitle', parent=styles['Title'], textColor=color, fontSize=20, spaceAfter=2)
    sub = ParagraphStyle('RSub', parent=styles['Normal'], alignment=1, textColor=colors.grey)
    small = ParagraphStyle('RSmall', parent=styles['Normal'], fontSize=8, textColor=colors.grey)

    def money(v):
        return f'Rs. {v:,.2f}'

    rows = [
        ('Receipt number', ctx['receipt_number']),
        ('Date', ctx['date'].strftime('%d %b %Y')),
        ('Student', ctx['student']),
        ('Admission number', ctx['admission_number']),
        ('Grade / Section', ctx['grade_section']),
        ('Fee type', ctx['fee_type']),
    ]
    # No saved template row: same default as the API (breakdown shown).
    show_breakdown = bool((template.show_head_breakdown if template is not None else True) and ctx.get('head_name'))
    if show_breakdown:
        rows.append(('Fee head', ctx['head_name']))
        rows.append(('Amount (excl. tax)', money(ctx['net'])))
        if ctx['tax'] and ctx['tax'] > 0:
            rows.append((f"GST @ {ctx['gst_percent']}%", money(ctx['tax'])))
        if ctx.get('discount') and ctx['discount'] > 0:
            rows.append(('Discount / scholarship on this fee', money(ctx['discount'])))
    rows += [
        ('Amount paid', money(ctx['amount'])),
        ('Payment method', ctx['method']),
    ]
    if ctx['transaction_id']:
        rows.append(('Transaction ID', ctx['transaction_id']))
    if ctx['late_fee'] and ctx['late_fee'] > 0:
        rows.append(('Late fee included in total payable', money(ctx['late_fee'])))
    rows.append(('Balance remaining', money(ctx['balance'])))
    if ctx['remarks']:
        rows.append(('Remarks', Paragraph(safe_para(ctx['remarks']), styles['Normal'])))

    story = []
    logo = None
    if template is not None and template.logo:
        try:
            if os.path.exists(template.logo.path):
                logo = template.logo.path
        except Exception:
            logo = None
    if logo:
        try:
            story.append(Image(logo, width=20 * mm, height=20 * mm, kind='proportional'))
        except Exception:
            logo = None
    if not logo:
        from kaksha.branding_assets import get_logo_image
        identity_logo = get_logo_image(organization, 20 * mm, 20 * mm)
        if identity_logo is not None:
            story.append(identity_logo)
    story.append(Paragraph(safe_text(get_school_name(organization)), title))
    if template is not None and template.header_text:
        for line in template.header_text.splitlines():
            if line.strip():
                story.append(Paragraph(safe_text(line.strip()), sub))
    if theme.custom:
        # Header band in the school colour; text on it uses the readable foreground.
        band = Table([[Paragraph('Fee Receipt', ParagraphStyle(
            'RBand', parent=styles['Normal'], alignment=1, fontSize=12, fontName='Helvetica-Bold',
            textColor=theme.foreground))]], colWidths=[165 * mm])
        band.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), theme.primary),
                                  ('TOPPADDING', (0, 0), (-1, -1), 5), ('BOTTOMPADDING', (0, 0), (-1, -1), 5)]))
        story += [band, Spacer(1, 10 * mm)]
    else:
        story += [Paragraph('Fee Receipt', sub), Spacer(1, 10 * mm)]
    table = Table(rows, colWidths=[65 * mm, 100 * mm])
    table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e0')),
        ('BACKGROUND', (0, 0), (0, -1), theme.tint if theme.custom else colors.HexColor('#f7fafc')),
        ('LINEABOVE', (0, 0), (-1, 0), 2, theme.primary if theme.custom else color),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    story += [table, Spacer(1, 12 * mm)]
    from kaksha.branding_assets import authority_block
    authority = authority_block(organization, 'receipt', 60 * mm)
    if authority is not None:
        # The school's signing authority replaces the template's typed signatory.
        story += [Spacer(1, 4 * mm), authority, Spacer(1, 4 * mm)]
    elif template is not None and template.signatory_name:
        sig = template.signatory_name
        if template.signatory_title:
            sig += f', {template.signatory_title}'
        story += [Spacer(1, 8 * mm), Paragraph('______________________', sub), Paragraph(safe_text(sig), sub),
                  Spacer(1, 4 * mm)]
    if template is not None and template.terms:
        story.append(Paragraph('Terms: ' + safe_para(template.terms), small))
    if template is not None and template.footer_text:
        story.append(Paragraph(safe_para(template.footer_text), sub))
    story.append(Paragraph('This is a computer generated receipt.', sub))
    if ctx.get('verify_url'):
        # Scan (or type the code) to check this receipt is genuine: shown by the school's own server.
        try:
            qr = Image(BytesIO(qr_png(ctx['verify_url'])), width=24 * mm, height=24 * mm)
            check = Table([[qr, Paragraph(
                'Scan to verify this receipt<br/>' f"Verification code: <b>{ctx['verify_code']}</b>", small)]],
                colWidths=[28 * mm, 80 * mm])
            check.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]))
            story += [Spacer(1, 6 * mm), check]
        except Exception:
            pass

    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, title=f"Receipt {ctx['receipt_number']}").build(story)
    return buffer.getvalue()


def generate_receipt_pdf(payment):
    """Return the receipt for a FeePayment as PDF bytes (school ReceiptTemplate applied)."""
    organization = getattr(payment.student_fee.student, 'organization', None)
    return render_receipt(_receipt_context(payment), organization, _template_for(organization))


def generate_sample_receipt_pdf(organization, template=None):
    """Sample receipt with dummy data so admins can preview their template."""
    return render_receipt(sample_context(), organization,
                          template if template is not None else _template_for(organization))
