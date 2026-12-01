"""
Server-side report export (PDF / Excel / CSV).

POST /reports/export/  {"report_type": "student|attendance|fee|academic",
                        "format": "pdf|excel|csv", "filters": {...}}

Staff/admin only (fee reports: school admin only), same school only. Rows come
from the same report endpoints the pages use, so the data is already
tenant-scoped.
"""
import csv
import io
from datetime import datetime

from django.http import HttpResponse
from rest_framework import status
from rest_framework.response import Response

from accounts.permissions import is_school_admin

from .views import (
    AcademicReportViewSet, AttendanceReportViewSet, FeeReportViewSet, ReportsViewSet, StudentReportViewSet,
)

FORMATS = {'pdf', 'excel', 'csv'}
CONTENT_TYPES = {
    'pdf': ('application/pdf', 'pdf'),
    'excel': ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'xlsx'),
    'csv': ('text/csv; charset=utf-8', 'csv'),
}


class _ExportRequest:
    """Minimal stand-in for the request the report actions read (user, school, query params)."""

    def __init__(self, request, params):
        self.user = request.user
        self.organization = getattr(request, 'organization', None)
        self.query_params = {k: v for k, v in params.items() if v not in (None, '')}
        self.data = {}


def _rows(request, report_type, filters):
    """(title, rows) for a report type, or a Response with an error."""
    if report_type == 'student':
        params = {k: filters.get(k) for k in ('status', 'section', 'search')}
        res = StudentReportViewSet().student_list(_ExportRequest(request, params))
        title = 'Student Report'
    elif report_type == 'attendance':
        params = {'date': filters.get('date_from') or filters.get('date'), 'section': filters.get('section')}
        res = AttendanceReportViewSet().daily_report(_ExportRequest(request, params))
        title = 'Daily Attendance Report'
    elif report_type == 'fee':
        if not is_school_admin(request.user):
            return Response({'error': 'Only school admins can export fee reports'}, status=status.HTTP_403_FORBIDDEN)
        params = {'section': filters.get('section'), 'status': filters.get('status')}
        res = FeeReportViewSet().pending_fees(_ExportRequest(request, params))
        title = 'Pending Fees Report'
    elif report_type == 'academic':
        params = {'exam': filters.get('exam_id') or filters.get('exam'), 'section': filters.get('section')}
        res = AcademicReportViewSet().exam_results(_ExportRequest(request, params))
        title = 'Exam Results Report'
    else:
        return Response({'error': f'Unsupported report_type: {report_type}'}, status=status.HTTP_400_BAD_REQUEST)
    if res.status_code != 200:
        return res
    return title, [dict(r) for r in res.data['results']]


def _render_csv(title, rows):
    buf = io.StringIO()
    if rows:
        writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return buf.getvalue().encode('utf-8')


def _render_excel(title, rows):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    if rows:
        headers = list(rows[0].keys())
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for r in rows:
            ws.append(['' if r.get(h) is None else str(r.get(h)) for h in headers])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _render_pdf(title, rows):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24)
    styles = getSampleStyleSheet()
    cell = styles['BodyText']
    cell.fontSize = 7
    cell.leading = 9
    story = [
        Paragraph(title, styles['Title']),
        Paragraph(f'Generated {datetime.now():%Y-%m-%d %H:%M} - {len(rows)} rows', styles['Normal']),
        Spacer(1, 10),
    ]
    if rows:
        headers = list(rows[0].keys())
        data = [[Paragraph(f'<b>{h.replace("_", " ").title()}</b>', cell) for h in headers]]
        for r in rows:
            data.append([Paragraph('' if r.get(h) is None else str(r.get(h)).replace('&', '&amp;').replace('<', '&lt;'),
                                   cell) for h in headers])
        table = Table(data, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.grey),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))
        story.append(table)
    else:
        story.append(Paragraph('No data for the selected filters.', styles['Normal']))
    doc.build(story)
    return out.getvalue()


_RENDERERS = {'pdf': _render_pdf, 'excel': _render_excel, 'csv': _render_csv}


class ReportExportViewSet(ReportsViewSet):
    required_feature = 'report_cards'

    def create(self, request):
        report_type = request.data.get('report_type')
        fmt = request.data.get('format', 'pdf')
        filters = request.data.get('filters') or {}
        if fmt not in FORMATS:
            return Response({'error': 'format must be pdf, excel or csv'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(filters, dict):
            return Response({'error': 'filters must be an object'}, status=status.HTTP_400_BAD_REQUEST)
        result = _rows(request, report_type, filters)
        if isinstance(result, Response):
            return result
        title, rows = result
        content_type, ext = CONTENT_TYPES[fmt]
        response = HttpResponse(_RENDERERS[fmt](title, rows), content_type=content_type)
        response['Content-Disposition'] = f'attachment; filename="{report_type}-report.{ext}"'
        return response
