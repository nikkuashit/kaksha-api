"""CSV / Excel / PDF output for header + rows tables, with an optional PDF watermark."""
import csv
import io
from datetime import datetime
from xml.sax.saxutils import escape

FORMATS = ('pdf', 'excel', 'csv')
CONTENT = {
    'pdf': ('application/pdf', 'pdf'),
    'excel': ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'xlsx'),
    'csv': ('text/csv; charset=utf-8', 'csv'),
}
WATERMARK_MAX = 60


def _safe(value):
    """Cell text; guards CSV/Excel formula injection."""
    if value is None:
        return ''
    s = str(value)
    return "'" + s if s[:1] in ('=', '+', '-', '@') and not _is_number(s) else s


def _is_number(s):
    try:
        float(s)
        return True
    except ValueError:
        return False


def clean_watermark(raw, school_name='', user_name='', today=None):
    """Request value -> stored dict, or {}. raw: {enabled, text} (text optional)."""
    if not isinstance(raw, dict) or not raw.get('enabled'):
        return {}
    text = str(raw.get('text') or '').strip()[:WATERMARK_MAX] or (school_name or 'CONFIDENTIAL')
    today = today or datetime.now()
    return {'enabled': True, 'text': text, 'user': user_name, 'date': today.strftime('%Y-%m-%d')}


def render_csv(title, headers, rows, watermark=None):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([_safe(h) for h in headers])
    for r in rows:
        w.writerow([_safe(v) for v in r])
    return buf.getvalue().encode('utf-8-sig')


def render_excel(title, headers, rows, watermark=None):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = (title or 'Report')[:31].replace('/', '-').replace(':', '-')
    ws.append([_safe(h) for h in headers])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for r in rows:
        ws.append([_safe(v) for v in r])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def render_pdf(title, headers, rows, watermark=None):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    watermark = watermark or {}
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=30)
    styles = getSampleStyleSheet()
    cell = styles['BodyText']
    cell.fontSize = 7
    cell.leading = 9
    story = [
        Paragraph(escape(title or 'Report'), styles['Title']),
        Paragraph(f'Generated {datetime.now():%Y-%m-%d %H:%M} - {len(rows)} rows', styles['Normal']),
        Spacer(1, 10),
    ]
    if rows:
        data = [[Paragraph(f'<b>{escape(str(h))}</b>', cell) for h in headers]]
        for r in rows:
            data.append([Paragraph(escape('' if v is None else str(v)), cell) for v in r])
        table = Table(data, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.grey),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))
        story.append(table)
    else:
        story.append(Paragraph('No data for the selected filters.', styles['Normal']))

    def decorate(canvas, _doc):
        if not watermark.get('enabled'):
            return
        w, h = landscape(A4)
        canvas.saveState()
        canvas.setFillColor(colors.Color(0.5, 0.5, 0.5, alpha=0.18))
        canvas.setFont('Helvetica-Bold', 48)
        canvas.translate(w / 2, h / 2)
        canvas.rotate(30)
        canvas.drawCentredString(0, 0, watermark.get('text', ''))
        canvas.restoreState()
        canvas.saveState()
        canvas.setFont('Helvetica', 7)
        canvas.setFillColor(colors.grey)
        canvas.drawString(24, 14, f"{watermark.get('text', '')}  |  {watermark.get('user', '')}  |  {watermark.get('date', '')}")
        canvas.restoreState()

    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return out.getvalue()


RENDERERS = {'pdf': render_pdf, 'excel': render_excel, 'csv': render_csv}


def render(fmt, title, headers, rows, watermark=None):
    return RENDERERS[fmt](title, headers, rows, watermark)
