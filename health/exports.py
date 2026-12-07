"""Emergency list exports (CSV and PDF) for a class."""
import csv
import io
from xml.sax.saxutils import escape

from django.utils import timezone

_FORMULA_START = ('=', '+', '-', '@', '\t', '\r')


def safe_cell(value):
    """Neutralise spreadsheet formula injection."""
    text = '' if value is None else str(value)
    if text.startswith(_FORMULA_START):
        return "'" + text
    return text


def _allergy_text(card):
    return '; '.join(
        f"{a.get('name', '')} ({a.get('severity', '')})" for a in card['allergies'])


def _condition_text(card):
    return '; '.join(c.get('name', '') for c in card['conditions'])


def _phones(card):
    return ' | '.join(
        f"{p['name']}: {p['phone']}" + (f" / {p['alternate_phone']}" if p['alternate_phone'] else '')
        for p in card['parents'])


HEADERS = ['Student', 'Roll', 'Parent phones (priority order)', 'Allergies', 'Conditions',
           'Emergency doctor', 'Consent to treat']


def _row(card):
    doctor = ' '.join(x for x in (card['emergency_doctor_name'], card['emergency_doctor_phone']) if x)
    return [card['name'], card.get('roll', ''), _phones(card), _allergy_text(card),
            _condition_text(card), doctor, 'Yes' if card['parent_consent_to_treat'] else 'No']


def build_csv(cards):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(HEADERS)
    for card in cards:
        writer.writerow([safe_cell(c) for c in _row(card)])
    return buf.getvalue().encode('utf-8-sig')


def build_pdf(cards, school_name, class_label, user):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    who = (user.get_full_name() or user.get_username()) if user else ''
    stamp = timezone.localdate().strftime('%d %b %Y')

    def decorate(canvas, doc):
        canvas.saveState()
        w, h = landscape(A4)
        canvas.setFont('Helvetica-Bold', 9)
        canvas.setFillColor(colors.HexColor('#b91c1c'))
        canvas.drawString(12 * mm, h - 8 * mm, 'Confidential: medical information')
        canvas.setFillColor(colors.HexColor('#555555'))
        canvas.setFont('Helvetica', 8)
        canvas.drawString(12 * mm, 7 * mm, f'Generated {stamp} by {who}')
        canvas.drawRightString(w - 12 * mm, 7 * mm, f'Page {doc.page}')
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm,
                            title='Emergency list', author='Kaksha')
    styles = getSampleStyleSheet()
    small = styles['BodyText'].clone('small', fontSize=8, leading=10)
    story = [Paragraph(escape(f'{school_name}: Emergency list, {class_label}'), styles['Title']),
             Spacer(1, 4 * mm)]
    data = [[Paragraph(f'<b>{h}</b>', small) for h in HEADERS]]
    for card in cards:
        data.append([Paragraph(escape(str(c)), small) for c in _row(card)])
    table = Table(data, repeatRows=1, colWidths=[38 * mm, 14 * mm, 62 * mm, 50 * mm, 40 * mm, 40 * mm, 20 * mm])
    table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.4, colors.grey),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e5e7eb')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    story.append(table)
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return buf.getvalue()
