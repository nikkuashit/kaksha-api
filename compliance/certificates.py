"""TC / CC issuing logic: numbering, dues check, student status side effects, PDF."""
import io
import re
from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from academics.models import AcademicYear, SchoolSettings, Student, StudentEnrollment
from tenants.audit import record_audit
from tenants.branding import get_school_name

from .models import CertificateSeries, IssuedCertificate


class FeeDuesError(Exception):
    def __init__(self, amount):
        self.amount = amount
        super().__init__(f'Student has unpaid fees of {amount}')


def fee_dues(student):
    from fees.models import StudentFee
    total = StudentFee.objects.filter(student=student).exclude(status='paid').aggregate(t=Sum('balance'))['t']
    return total or Decimal('0.00')


def resolve_year(organization, year_id=None):
    qs = AcademicYear.all_objects.filter(organization=organization)
    if year_id:
        year = qs.filter(id=year_id).first()
        if year is None:
            raise ValidationError({'academic_year': 'Academic year not found.'})
        return year
    ss = SchoolSettings.all_objects.filter(organization=organization).first()
    year = (ss.current_academic_year if ss and ss.current_academic_year_id else None) \
        or qs.filter(is_current=True).first()
    if year is None:
        raise ValidationError({'academic_year': 'No current academic year; choose one.'})
    return year


def clean_prefix(value):
    if value is not None and not isinstance(value, str):
        raise ValidationError({'prefix': 'Prefix must be text (1-10 letters or digits).'})
    value = (value or '').strip().upper()
    if not re.fullmatch(r'[A-Z0-9]{1,10}', value):
        raise ValidationError({'prefix': 'Use 1-10 letters or digits.'})
    return value


def get_series(organization, cert_type, year, lock=False):
    qs = CertificateSeries.all_objects
    if lock:
        qs = qs.select_for_update()
    series = qs.filter(organization=organization, cert_type=cert_type, academic_year=year).first()
    if series is None:
        try:
            with transaction.atomic():
                series = CertificateSeries.all_objects.create(
                    organization=organization, cert_type=cert_type, academic_year=year,
                    prefix=CertificateSeries.DEFAULT_PREFIX[cert_type])
        except IntegrityError:
            pass
        series = qs.get(organization=organization, cert_type=cert_type, academic_year=year)
    return series


def format_number(prefix, year, serial):
    year_part = re.sub(r'[^A-Za-z0-9-]+', '-', year.name).strip('-')
    return f'{prefix}-{year_part}-{serial:04d}'


def _apply_transfer(student, issue_date, reason):
    """Mirror academics StudentEnrollment.withdraw: mark the student as transferred.

    Returns a snapshot of everything that was changed so a cancellation can undo it.
    """
    enrollment = StudentEnrollment.objects.filter(student=student, is_current=True).first()
    snapshot = {
        'student_status': student.status,
        'student_section': str(student.current_section_id) if student.current_section_id else None,
        'enrollment': None,
    }
    if enrollment is not None:
        snapshot['enrollment'] = {
            'id': str(enrollment.id), 'status': enrollment.status, 'exit_reason': enrollment.exit_reason,
            'is_current': enrollment.is_current,
            'exit_date': enrollment.exit_date.isoformat() if enrollment.exit_date else None,
            'notes': enrollment.notes,
        }
        enrollment.status = 'transferred'
        enrollment.exit_reason = 'transferred'
        enrollment.is_current = False
        enrollment.exit_date = issue_date
        enrollment.notes = f'{enrollment.notes}\nTransfer certificate issued. Reason: {reason}'.strip()
        enrollment.save()
    student.status = 'transferred'
    student.current_section = None
    student.save(update_fields=['status', 'current_section'])
    return snapshot


@transaction.atomic
def issue_certificate(request, organization, *, cert_type, student, issue_date=None, reason='',
                      last_class='', conduct='Good', remarks='', acknowledge_dues=False,
                      duplicate_of=None, academic_year=None):
    year = resolve_year(organization, academic_year)
    # Serialise issuing per student: lock the student row, then read status / existing certificates, so two
    # concurrent requests cannot both pass the "no original issued yet" check. The series row is locked next.
    student = Student.all_objects.select_for_update().get(pk=student.pk)
    today = timezone.localdate()
    issue_date = issue_date or today
    if issue_date > today:
        raise ValidationError({'issue_date': 'The issue date cannot be in the future.'})
    original = None
    if duplicate_of is not None:
        original = IssuedCertificate.all_objects.filter(
            organization=organization, id=duplicate_of, cert_type=cert_type, student=student).first()
        if original is None:
            raise ValidationError({'duplicate_of': 'Original certificate not found for this student.'})
    else:
        if cert_type == 'tc' and student.status != 'active':
            raise ValidationError({'student': 'Only an active student can be issued a transfer certificate.'})
        exists = IssuedCertificate.all_objects.filter(
            organization=organization, student=student, cert_type=cert_type, status='issued').exists()
        if exists:
            raise ValidationError({'student': 'A certificate is already issued; issue a duplicate copy instead '
                                              '(cancel the original first if it was wrong).'})

    dues = fee_dues(student) if cert_type == 'tc' else Decimal('0.00')
    if dues > 0 and not acknowledge_dues:
        raise FeeDuesError(dues)

    section = student.current_section
    if not last_class and section is not None:
        last_class = section.full_name

    series = get_series(organization, cert_type, year, lock=True)
    serial = series.last_number + 1
    cert = IssuedCertificate(
        organization=organization, cert_type=cert_type, series=series, serial=serial,
        number=format_number(series.prefix, year, serial), academic_year=year, student=student,
        issue_date=issue_date, reason=reason, last_class=last_class, conduct=conduct or 'Good',
        remarks=remarks, is_duplicate=original is not None, duplicate_of=original,
        dues_amount=dues, dues_acknowledged=bool(dues > 0 and acknowledge_dues),
        issued_by=request.user if request.user.is_authenticated else None)
    if cert_type == 'tc' and original is None:
        cert.transfer_snapshot = _apply_transfer(student, issue_date, reason)
    cert.save()
    series.last_number = serial
    series.save(update_fields=['last_number'])

    record_audit(request, organization, f'{cert_type}_issue', cert, after={
        'number': cert.number, 'student': str(student.id), 'duplicate': cert.is_duplicate,
        'dues': str(dues), 'dues_acknowledged': cert.dues_acknowledged})
    return cert


@transaction.atomic
def cancel_certificate(request, cert, reason):
    if cert.status == 'cancelled':
        raise ValidationError({'detail': 'Certificate is already cancelled.'})
    if not reason:
        raise ValidationError({'reason': 'A reason is required.'})
    cert.cancel(request.user, reason)
    restored, warning = _revert_transfer(cert)
    cert.transfer_warning = warning
    record_audit(request, cert.organization, f'{cert.cert_type}_cancel', cert,
                 extra={'reason': reason, 'transfer_reverted': restored, 'warning': warning})
    return cert


def _revert_transfer(cert):
    """Undo what issuing a TC did to the student, unless things changed since (never clobber).

    -> (restored: bool, warning: str)
    """
    snap = cert.transfer_snapshot or {}
    if cert.cert_type != 'tc' or cert.is_duplicate or not snap:
        return False, ''
    student = Student.all_objects.select_for_update().get(pk=cert.student_id)
    if IssuedCertificate.all_objects.filter(student=student, cert_type='tc', status='issued').exists():
        return False, 'Another transfer certificate is still issued for this student; status left unchanged.'
    if student.status != 'transferred' or student.current_section_id is not None:
        return False, ('The student record was changed after the TC was issued; status and section '
                       'were not restored. Review the student manually.')
    if StudentEnrollment.objects.filter(student=student, is_current=True).exists():
        return False, ('The student has been re-enrolled since the TC was issued; status and section '
                       'were not restored.')
    section_id = snap.get('student_section')
    if section_id:
        from academics.models import Section
        if not Section.objects.filter(pk=section_id).exists():
            section_id = None
    student.status = snap.get('student_status') or 'active'
    student.current_section_id = section_id
    student.save(update_fields=['status', 'current_section'])
    en = snap.get('enrollment')
    if en:
        enrollment = StudentEnrollment.objects.filter(pk=en['id'], student=student).first()
        if enrollment is not None:
            enrollment.status = en['status']
            enrollment.exit_reason = en['exit_reason']
            enrollment.is_current = en['is_current']
            enrollment.exit_date = date.fromisoformat(en['exit_date']) if en['exit_date'] else None
            enrollment.notes = en['notes']
            enrollment.save()
    return True, ''


def verify_url(request, cert):
    base = request.build_absolute_uri('/compliance/verify/')
    return f'{base}?org={cert.organization.slug}&number={cert.number}'


def render_pdf(request, cert):
    """Single-page A4 certificate on the school's letterhead, with a QR to the public verify URL."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Frame, Paragraph, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    from id_cards.pdf_generator import _make_qr_image_reader

    org = cert.organization
    ss = SchoolSettings.all_objects.filter(organization=org).first()
    student = cert.student
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    ink = colors.HexColor('#2d3748')
    from kaksha.branding_assets import get_theme
    theme = get_theme(org, default='#2d3748')     # unset => the original slate look
    head_ink = theme.ink                          # school name / title colour (readable on white)

    # Letterhead
    y = h - 0.8 * inch
    from kaksha.branding_assets import authority_block, get_logo_path
    logo_path = get_logo_path(org)
    if logo_path:
        try:
            c.drawImage(logo_path, 0.8 * inch, y - 0.7 * inch, width=0.8 * inch, height=0.8 * inch,
                        preserveAspectRatio=True, mask='auto')
        except Exception:
            pass
    c.setFillColor(head_ink)
    c.setFont('Helvetica-Bold', 18)
    c.drawCentredString(w / 2, y - 0.1 * inch, get_school_name(org))
    c.setFillColor(ink)
    c.setFont('Helvetica', 9)
    line = y - 0.3 * inch
    for text in [ss.address if ss else '', ' | '.join(x for x in [ss.phone if ss else '', ss.email if ss else ''] if x)]:
        if text:
            c.drawCentredString(w / 2, line, text.replace('\n', ', ')[:110])
            line -= 0.17 * inch
    if theme.custom:    # page border in the school colour
        c.setStrokeColor(theme.primary)
        c.setLineWidth(2)
        c.rect(0.4 * inch, 0.4 * inch, w - 0.8 * inch, h - 0.8 * inch, stroke=1, fill=0)
    c.setStrokeColor(theme.primary)
    c.setLineWidth(1.2)
    c.line(0.8 * inch, h - 1.75 * inch, w - 0.8 * inch, h - 1.75 * inch)

    title = 'TRANSFER CERTIFICATE' if cert.cert_type == 'tc' else 'CHARACTER CERTIFICATE'
    c.setFillColor(head_ink)
    c.setFont('Helvetica-Bold', 15)
    c.drawCentredString(w / 2, h - 2.2 * inch, title)
    c.setFillColor(ink)
    if cert.is_duplicate:
        c.setFillColor(colors.HexColor('#c53030'))
        c.setFont('Helvetica-Bold', 11)
        c.drawCentredString(w / 2, h - 2.45 * inch, 'DUPLICATE COPY')
        c.setFillColor(ink)
    c.setFont('Helvetica', 10)
    c.drawString(0.8 * inch, h - 2.75 * inch, f'Register No: {cert.number}')
    c.drawRightString(w - 0.8 * inch, h - 2.75 * inch, f'Date of issue: {cert.issue_date.strftime("%d-%m-%Y")}')

    styles = getSampleStyleSheet()
    body = ParagraphStyle('b', parent=styles['Normal'], fontSize=11, leading=18)
    name = escape(student.full_name)
    if cert.cert_type == 'tc':
        rows = [
            ('Name of student', name),
            ('Admission number', escape(student.admission_number)),
            ('Date of birth', student.date_of_birth.strftime('%d-%m-%Y')),
            ('Date of admission', student.admission_date.strftime('%d-%m-%Y')),
            ('Class last studied', escape(cert.last_class or '-')),
            ('Reason for leaving', escape(cert.reason or '-')),
            ('General conduct', escape(cert.conduct)),
            ('Fee dues', 'Cleared' if cert.dues_amount <= 0 else f'Outstanding Rs. {cert.dues_amount} (acknowledged)'),
        ]
        data = [[Paragraph(f'<b>{k}</b>', body), Paragraph(v, body)] for k, v in rows]
        t = Table(data, colWidths=[2.2 * inch, 4.4 * inch])
        t.setStyle(TableStyle([('GRID', (0, 0), (-1, -1), 0.4, colors.grey), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]
                              + ([('BACKGROUND', (0, 0), (0, -1), theme.tint)] if theme.custom else [])))
        flow = [Paragraph('This is to certify that the particulars given below are correct as per the school records.', body),
                Spacer(1, 0.2 * inch), t]
    else:
        flow = [Paragraph(
            f'This is to certify that <b>{name}</b> (Admission No. {escape(student.admission_number)}) '
            f'has been a student of this school, last in <b>{escape(cert.last_class or "-")}</b>. '
            f'During this period the conduct and character of the student has been <b>{escape(cert.conduct)}</b>.',
            body)]
        if cert.reason:
            flow += [Spacer(1, 0.1 * inch), Paragraph(f'Purpose: {escape(cert.reason)}', body)]
    if cert.remarks:
        flow += [Spacer(1, 0.1 * inch), Paragraph(f'Remarks: {escape(cert.remarks)}', body)]
    Frame(0.8 * inch, 3.0 * inch, w - 1.6 * inch, h - 6.0 * inch, showBoundary=0).addFromList(flow, c)

    # QR + signature
    qr = _make_qr_image_reader(verify_url(request, cert))
    c.drawImage(qr, 0.8 * inch, 1.2 * inch, width=1.1 * inch, height=1.1 * inch)
    c.setFont('Helvetica', 7)
    c.drawString(0.8 * inch, 1.05 * inch, 'Scan to verify this certificate')
    c.setFont('Helvetica', 10)
    block = authority_block(org, 'certificate', 2.4 * inch)
    if block is not None:
        # Signature image above the rule, then name + designation (replaces the blank line).
        bw, bh = block.wrapOn(c, 2.4 * inch, 2 * inch)
        block.drawOn(c, w - 0.8 * inch - bw, 1.2 * inch)
    else:
        c.line(w - 3.2 * inch, 1.5 * inch, w - 0.8 * inch, 1.5 * inch)
        c.drawCentredString(w - 2.0 * inch, 1.3 * inch, 'Principal')

    if cert.status == 'cancelled':
        c.saveState()
        c.setFillColor(colors.Color(0.8, 0.1, 0.1, alpha=0.25))
        c.setFont('Helvetica-Bold', 90)
        c.translate(w / 2, h / 2)
        c.rotate(35)
        c.drawCentredString(0, 0, 'CANCELLED')
        c.restoreState()
    c.showPage()
    c.save()
    return buf.getvalue()
