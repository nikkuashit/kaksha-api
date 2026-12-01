"""
Fee receipt PDF (ReportLab platypus, same conventions as the other PDFs:
school name from tenants.branding, logo from academics.SchoolSettings, accent
colour from config.ThemeConfig). No QR code: the project has no receipt
verification convention (only certificates have one).
"""
import os
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

DEFAULT_COLOR = '#1e3a8a'


def _theme_color():
    try:
        from config.models import ThemeConfig
        theme = ThemeConfig.objects.first()
        if theme and theme.primary_color:
            return colors.HexColor(theme.primary_color)
    except Exception:
        pass
    return colors.HexColor(DEFAULT_COLOR)


def _logo_path(organization):
    try:
        from academics.models import SchoolSettings
        s = SchoolSettings.all_objects.filter(organization=organization).first()
        if s and s.logo and os.path.exists(s.logo.path):
            return s.logo.path
    except Exception:
        pass
    return None


def generate_receipt_pdf(payment):
    """Return the receipt for a FeePayment as PDF bytes."""
    from tenants.branding import get_school_name

    student_fee = payment.student_fee
    student = student_fee.student
    organization = getattr(student, 'organization', None)
    color = _theme_color()
    styles = getSampleStyleSheet()
    title = ParagraphStyle('RTitle', parent=styles['Title'], textColor=color, fontSize=20, spaceAfter=2)
    sub = ParagraphStyle('RSub', parent=styles['Normal'], alignment=1, textColor=colors.grey)

    section = getattr(student, 'current_section', None)
    grade_section = section.full_name if section else (
        student_fee.fee_structure.grade.name if student_fee.fee_structure_id else '')
    fee_type = student_fee.fee_structure.fee_type.name if student_fee.fee_structure_id else ''
    late_fee = student_fee.late_fee_amount

    rows = [
        ('Receipt number', payment.receipt_number),
        ('Date', payment.payment_date.strftime('%d %b %Y')),
        ('Student', student.full_name),
        ('Admission number', student.admission_number),
        ('Grade / Section', grade_section),
        ('Fee type', fee_type),
        ('Amount paid', f'Rs. {payment.amount:,.2f}'),
        ('Payment method', payment.get_payment_method_display()),
    ]
    if payment.transaction_id:
        rows.append(('Transaction ID', payment.transaction_id))
    if late_fee and late_fee > 0:
        rows.append(('Late fee included in total payable', f'Rs. {late_fee:,.2f}'))
    rows.append(('Balance remaining', f'Rs. {student_fee.amount_due:,.2f}'))
    if payment.remarks:
        rows.append(('Remarks', Paragraph(payment.remarks, styles['Normal'])))

    story = []
    logo = _logo_path(organization)
    if logo:
        try:
            story.append(Image(logo, width=20 * mm, height=20 * mm, kind='proportional'))
        except Exception:
            pass
    story += [
        Paragraph(get_school_name(organization), title),
        Paragraph('Fee Receipt', sub),
        Spacer(1, 10 * mm),
    ]
    table = Table(rows, colWidths=[65 * mm, 100 * mm])
    table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e0')),
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#f7fafc')),
        ('LINEABOVE', (0, 0), (-1, 0), 2, color),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    story += [table, Spacer(1, 12 * mm),
              Paragraph('This is a computer generated receipt.', sub)]

    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, title=f'Receipt {payment.receipt_number}').build(story)
    return buffer.getvalue()
