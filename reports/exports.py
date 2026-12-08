"""
Server-side report export (PDF / Excel / CSV).

POST /reports/export/  {"report_type": "student|attendance|fee|academic|staff",
                        "format": "pdf|excel|csv", "filters": {...}}

Staff/admin only (fee and staff reports: school admin only), same school only. Rows come
from the same report endpoints the pages use, so the data is already
tenant-scoped.
"""
import csv
import io
import uuid
from datetime import datetime

from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from accounts.permissions import is_school_admin
from kaksha.csv_safe import safe_cell, safe_sheet_title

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


def staff_rows(request, filters):
    """
    Staff directory + attendance summary, one row per employee of the school.

    filters: department (id), status (employment_status), date_from / date_to (YYYY-MM-DD;
    default: first of this month .. today), search (name / employee code).
    Columns: employee_code, name, email, department, designation, employment_status,
    employment_type, joining_date, working_days_recorded, days_present (checked in/out),
    days_half, days_absent, days_on_leave, hours_worked (sum over the period).
    """
    from django.db.models import Count, Q, Sum
    from django.utils import timezone
    from hr.models import EmployeeProfile
    from tenants.mixins import scope_by_organization

    today = timezone.localdate()
    try:
        start = datetime.strptime(filters.get('date_from') or '', '%Y-%m-%d').date()
    except ValueError:
        start = today.replace(day=1)
    try:
        end = datetime.strptime(filters.get('date_to') or '', '%Y-%m-%d').date()
    except ValueError:
        end = today
    qs = scope_by_organization(EmployeeProfile.objects.all(), request).select_related(
        'user', 'department', 'designation')
    if filters.get('department'):
        try:
            qs = qs.filter(department_id=uuid.UUID(str(filters['department'])))
        except ValueError:
            return Response({'error': 'Invalid department'}, status=status.HTTP_400_BAD_REQUEST)
    if filters.get('status'):
        qs = qs.filter(employment_status=filters['status'])
    if filters.get('search'):
        term = filters['search']
        qs = qs.filter(Q(user__first_name__icontains=term) | Q(user__last_name__icontains=term)
                       | Q(employee_code__icontains=term))
    window = Q(attendance_records__date__gte=start, attendance_records__date__lte=end)
    qs = qs.annotate(
        n_rec=Count('attendance_records', filter=window),
        n_present=Count('attendance_records', filter=window & Q(
            attendance_records__status__in=['checked_in', 'checked_out'])),
        n_half=Count('attendance_records', filter=window & Q(attendance_records__status='half_day')),
        n_absent=Count('attendance_records', filter=window & Q(attendance_records__status='absent')),
        n_leave=Count('attendance_records', filter=window & Q(attendance_records__status='on_leave')),
        hours=Sum('attendance_records__hours_worked', filter=window),
    ).order_by('employee_code')
    rows = [{
        'employee_code': e.employee_code,
        'name': e.full_name,
        'email': e.user.email,
        'department': e.department.name if e.department else '',
        'designation': e.designation.name if e.designation else '',
        'employment_status': e.employment_status,
        'employment_type': e.employment_type,
        'joining_date': e.joining_date.isoformat() if e.joining_date else '',
        'working_days_recorded': e.n_rec,
        'days_present': e.n_present,
        'days_half': e.n_half,
        'days_absent': e.n_absent,
        'days_on_leave': e.n_leave,
        'hours_worked': float(e.hours or 0),
    } for e in qs]
    return f'Staff Report ({start} to {end})', rows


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
    elif report_type == 'staff':
        if not is_school_admin(request.user):
            return Response({'error': 'Only school admins can export staff reports'}, status=status.HTTP_403_FORBIDDEN)
        return staff_rows(request, filters)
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
        writer.writerows([{k: safe_cell(v) for k, v in r.items()} for r in rows])
    return buf.getvalue().encode('utf-8')


def _render_excel(title, rows):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = safe_sheet_title(title)
    if rows:
        headers = list(rows[0].keys())
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for r in rows:
            ws.append([safe_cell('' if r.get(h) is None else str(r.get(h))) for h in headers])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _render_pdf(title, rows):
    from reportlab.lib import colors
    from xml.sax.saxutils import escape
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
        Paragraph(escape(str(title)), styles['Title']),
        Paragraph(f'Generated {timezone.localtime():%Y-%m-%d %H:%M} - {len(rows)} rows', styles['Normal']),
        Spacer(1, 10),
    ]
    if rows:
        headers = list(rows[0].keys())
        data = [[Paragraph(f'<b>{escape(h.replace("_", " ").title())}</b>', cell) for h in headers]]
        for r in rows:
            data.append([Paragraph('' if r.get(h) is None else escape(str(r.get(h))),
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
