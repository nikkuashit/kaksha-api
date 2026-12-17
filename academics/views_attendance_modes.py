"""
Attendance mode endpoints (daily / period-by-period).

    GET|PATCH /academics/attendance-settings/current/
    GET /academics/attendance/period-roster/?section=&date=&period=
    GET /academics/attendance/my-periods/?date=
    GET /academics/attendance/day-summary/?student=&from=&to=[&include_empty=1]
    GET /academics/attendance/absentees/?date=&section=&period=&status=&grade=[&format=csv]
    GET /academics/attendance/chronic-absence/?from=&to=&section=&threshold_percent=&min_days=

Marking itself (bulk-create / mark-all-present) lives in AttendanceViewSet. The one
day-status rule is academics.attendance_modes.derive_day_status.
"""
import csv
import math
from collections import defaultdict
from datetime import timedelta

from django.db.models import Count
from django.http import HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import serializers, status as http
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsSchoolAdmin, IsStaffOrAdmin, get_role
from kaksha.csv_safe import safe_cell
from tenants.audit import record_audit
from tenants.mixins import require_organization

from . import attendance_modes as am
from .models import Attendance, AttendanceSettings, Section, Student
from .serializers_attendance_modes import AttendanceModeSettingsSerializer

MAX_RANGE_DAYS = 366
ADMIN_ROLES = ('school_admin', 'super_admin')


# --------------------------------------------------------------------------- helpers

def _date_param(request, name, default=None, required=False):
    raw = request.query_params.get(name)
    if not raw:
        if required:
            raise ValidationError({name: f'{name} is required (YYYY-MM-DD).'})
        return default
    try:
        value = parse_date(raw)
    except ValueError:
        value = None
    if value is None:
        raise ValidationError({name: f'{name} must be a date like 2026-12-31.'})
    return value


def _range(request, default_days=30):
    today = timezone.localdate()
    end = _date_param(request, 'to', today)
    start = _date_param(request, 'from', end - timedelta(days=default_days))
    if start > end:
        raise ValidationError({'from': 'from must not be after to.'})
    if (end - start).days > MAX_RANGE_DAYS:
        raise ValidationError({'from': f'The range can be at most {MAX_RANGE_DAYS} days.'})
    return start, end


def _org_attendance(org):
    return Attendance.objects.filter(student__organization=org)


def _org_section(org, section_id):
    try:
        section = Section.objects.select_related('grade', 'class_teacher').filter(
            academic_year__organization=org, id=section_id).first()
    except (ValueError, Exception):
        section = None
    if section is None:
        raise NotFound('Section not found.')
    return section


def _is_admin(request):
    return get_role(request.user) in ADMIN_ROLES


def _csv_cell(value):
    return safe_cell(value)


# --------------------------------------------------------------------------- settings

class AttendanceSettingsCurrentView(APIView):
    """GET (any signed-in member of the school) / PATCH (school admin) the school's attendance settings."""
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.request.method not in ('GET', 'HEAD', 'OPTIONS'):
            return [IsSchoolAdmin()]
        return super().get_permissions()

    def get(self, request):
        org = require_organization(request)
        row = am.get_attendance_settings(org)
        return Response({**AttendanceModeSettingsSerializer(row).data, 'warning': None})

    def patch(self, request):
        org = require_organization(request)
        row = am.get_attendance_settings(org)
        before = AttendanceModeSettingsSerializer(row).data
        ser = AttendanceModeSettingsSerializer(row, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        new_mode = ser.validated_data.get('mode', row.mode)
        mode_changed = new_mode != row.mode
        warning = None
        if mode_changed:
            today = timezone.localdate()
            from .models import AcademicYear
            year_ids = list(AcademicYear.all_objects.filter(organization=org, is_current=True).values_list('id', flat=True))
            qs = _org_attendance(org)
            if qs.filter(date=today).exists() or (year_ids and qs.filter(academic_year_id__in=year_ids).exists()):
                warning = am.MODE_SWITCH_WARNING
        row = ser.save()
        if mode_changed:
            profile = getattr(request.user, 'profile', None)
            row.mode_changed_at = timezone.now()
            row.mode_changed_by = profile
            row.save(update_fields=['mode_changed_at', 'mode_changed_by', 'updated_at'])
        after = AttendanceModeSettingsSerializer(row).data
        record_audit(request, org, 'update', row, before=dict(before), after=dict(after),
                     extra={'mode': row.mode, 'mode_changed': mode_changed})
        return Response({**after, 'warning': warning})


# --------------------------------------------------------------------------- period roster

class PeriodRosterView(APIView):
    permission_classes = [IsStaffOrAdmin]

    def get(self, request):
        org = require_organization(request)
        if am.get_mode(org) != am.PERIOD:
            raise ValidationError({'detail': 'This school marks attendance once a day; there is no period roster.'})
        section = _org_section(org, request.query_params.get('section'))
        date = _date_param(request, 'date', required=True)
        from timetable.models import Period
        period = Period.all_objects.filter(organization=org, id=request.query_params.get('period') or None).first() \
            if request.query_params.get('period') else None
        if period is None:
            raise ValidationError({'period': 'A valid period of this school is required.'})
        students = list(Student.objects.filter(organization=org, current_section=section, status='active')
                        .order_by('roll_number', 'first_name'))
        marks = {a.student_id: a for a in Attendance.objects.filter(
            section=section, date=date, period=period, student__in=students)}
        from student_leave.services import covered_student_ids
        on_leave_ids = covered_student_ids(org, date, [s.id for s in students])
        rows = []
        for s in students:
            m = marks.get(s.id)
            rows.append({
                'student_id': str(s.id), 'name': s.full_name, 'admission_number': s.admission_number,
                'roll_number': s.roll_number,
                'status': m.status if m else None, 'remarks': m.remarks if m else '',
                'attendance_id': str(m.id) if m else None,
                'on_leave': str(s.id) in on_leave_ids,
            })
        return Response({
            'mode': am.PERIOD, 'section_id': str(section.id), 'section_name': section.full_name,
            'date': date.isoformat(), 'period_id': str(period.id), 'period_name': period.name,
            'total_students': len(rows), 'marked': len(marks), 'students': rows,
        })


# --------------------------------------------------------------------------- my periods

def _counts(org, date, section_ids, period_ids=None):
    """{(section_id, period_id|None): {status: n}} of marks on `date`."""
    qs = _org_attendance(org).filter(date=date, section_id__in=section_ids)
    if period_ids is not None:
        qs = qs.filter(period_id__in=period_ids)
    out = defaultdict(lambda: defaultdict(int))
    for r in qs.values('section_id', 'period_id', 'status').annotate(n=Count('id')):
        out[(r['section_id'], r['period_id'])][r['status']] = r['n']
    return out


def _strength(org, section_ids):
    return {r['current_section_id']: r['n'] for r in Student.objects.filter(
        organization=org, status='active', current_section_id__in=section_ids,
    ).values('current_section_id').annotate(n=Count('id'))}


class MyPeriodsView(APIView):
    permission_classes = [IsStaffOrAdmin]

    def get(self, request):
        from timetable.models import SubstitutionEntry, TimetableEntry
        org = require_organization(request)
        date = _date_param(request, 'date', timezone.localdate())
        mode = am.get_mode(org)
        profile = getattr(request.user, 'profile', None)

        if mode == am.DAILY:
            sections = list(Section.objects.filter(
                academic_year__organization=org, class_teacher=profile, is_active=True,
            ).select_related('grade').order_by('grade__number', 'name')) if profile else []
            ids = [s.id for s in sections]
            strength = _strength(org, ids)
            recs = defaultdict(list)
            for r in am.day_records(_org_attendance(org).filter(date=date, section_id__in=ids), org):
                recs[r['section_id']].append(r)
            items = []
            for s in sections:
                rs = recs.get(s.id, [])
                items.append({
                    'section_id': str(s.id), 'section_name': s.full_name,
                    'marked': len(rs),
                    'present_count': sum(1 for r in rs if am.is_present(r)),
                    'absent_count': sum(1 for r in rs if r['status'] == 'absent'),
                    'total_students': strength.get(s.id, 0),
                })
            return Response({'mode': am.DAILY, 'date': date.isoformat(), 'sections': items, 'items': items})

        entries = {e.id: (e, False) for e in am.scheduled_entries(org, date, teacher_user=request.user)}
        active = am.SUBSTITUTION_ACTIVE
        if entries:
            for out_id in SubstitutionEntry.objects.filter(
                    original_entry_id__in=list(entries), date=date, status__in=active,
            ).values_list('original_entry_id', flat=True):
                entries.pop(out_id, None)
        sub_entry_ids = list(SubstitutionEntry.objects.filter(
            substitute_teacher__user=request.user, date=date, status__in=active,
            original_entry__template__academic_year__organization=org, original_entry__is_active=True,
        ).values_list('original_entry_id', flat=True))
        if sub_entry_ids:
            for e in TimetableEntry.objects.filter(id__in=sub_entry_ids).select_related(
                    'section__grade', 'subject', 'period'):
                entries[e.id] = (e, True)

        section_ids = {e.section_id for e, _ in entries.values()}
        counts = _counts(org, date, section_ids, {e.period_id for e, _ in entries.values()}) if entries else {}
        strength = _strength(org, section_ids) if entries else {}
        items = []
        for e, is_sub in sorted(entries.values(), key=lambda x: (x[0].period.start_time, x[0].section.full_name)):
            c = counts.get((e.section_id, e.period_id), {}) if entries else {}
            marked = sum(c.values()) if c else 0
            total = strength.get(e.section_id, 0)
            items.append({
                'entry_id': str(e.id), 'period_id': str(e.period_id), 'period_name': e.period.name,
                'start_time': e.period.start_time.strftime('%H:%M'), 'end_time': e.period.end_time.strftime('%H:%M'),
                'section_id': str(e.section_id), 'section_name': e.section.full_name,
                'subject': e.subject.name if e.subject else '',
                'is_substitution': is_sub,
                'marked': marked,
                'is_marked': marked > 0 and marked >= total,
                'present_count': (c.get('present', 0) + c.get('late', 0)) if c else 0,
                'absent_count': c.get('absent', 0) if c else 0,
                'total_students': total,
            })
        return Response({'mode': am.PERIOD, 'date': date.isoformat(), 'items': items})


# --------------------------------------------------------------------------- day summary

class DaySummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def _student(self, request, org):
        raw = request.query_params.get('student')
        if not raw:
            raise ValidationError({'student': 'student is required.'})
        role = get_role(request.user)
        profile = getattr(request.user, 'profile', None)
        try:
            if role == 'parent':
                from .models_safety import students_of_parent_profile
                qs = students_of_parent_profile(profile).filter(organization=org)
            elif role == 'student':
                own = getattr(profile, 'student_record', None) if profile else None
                qs = Student.objects.filter(organization=org, id=own.id) if own else Student.objects.none()
            elif role in ('school_staff', 'school_admin', 'super_admin'):
                qs = Student.objects.filter(organization=org)
            else:
                raise PermissionDenied('Not allowed.')
            student = qs.filter(id=raw).first()
        except (ValueError, Exception) as exc:
            if isinstance(exc, PermissionDenied):
                raise
            student = None
        if student is None:
            raise NotFound('Student not found.')
        return student

    def get(self, request):
        org = require_organization(request)
        student = self._student(request, org)
        start, end = _range(request)
        qs = Attendance.objects.filter(student=student, date__gte=start, date__lte=end)
        threshold = am.get_threshold(org)
        recs = am.collapse_days(qs.values(*am.ROW_FIELDS), threshold)
        names = {}
        period_ids = {p['period_id'] for r in recs for p in r['periods']}
        if period_ids:
            from timetable.models import Period
            names = {p.id: (p.name, p.display_order, p.start_time)
                     for p in Period.all_objects.filter(id__in=period_ids)}
        by_date = {r['date']: r for r in recs}
        results = []
        day = start
        include_empty = request.query_params.get('include_empty') in ('1', 'true', 'yes')
        while day <= end:
            r = by_date.get(day)
            if r is not None:
                periods = sorted(r['periods'], key=lambda p: (names.get(p['period_id'], ('', 0, None))[1:] or (0,)))
                results.append({
                    'date': day.isoformat(), 'status': r['status'],
                    'present_periods': r['present_periods'], 'total_periods': r['total_periods'],
                    'periods': [{'period_id': str(p['period_id']),
                                 'period_name': names.get(p['period_id'], ('', 0, None))[0],
                                 'status': p['status']} for p in periods],
                })
            elif include_empty:
                results.append({'date': day.isoformat(), 'status': 'no_record', 'present_periods': 0,
                                'total_periods': 0, 'periods': []})
            day += timedelta(days=1)
        return Response({'mode': am.get_mode(org), 'student': str(student.id),
                         'from': start.isoformat(), 'to': end.isoformat(), 'results': results})


# --------------------------------------------------------------------------- absentees

def _scoped_section_ids(request, org):
    """None = every section (admin); otherwise the sections the teacher teaches."""
    if _is_admin(request):
        return None
    profile = getattr(request.user, 'profile', None)
    return am.teacher_section_ids(org, profile) if profile else set()


class AbsenteesView(APIView):
    permission_classes = [IsStaffOrAdmin]

    def perform_content_negotiation(self, request, force=False):
        # `?format=csv` is ours, not DRF's renderer override (which would 404): always answer via get()
        renderer = self.get_renderers()[0]
        return renderer, renderer.media_type

    def get(self, request):
        org = require_organization(request)
        date = _date_param(request, 'date', timezone.localdate())
        wanted = request.query_params.get('status') or 'absent'
        if wanted not in ('absent', 'late', 'excused', 'partial', 'present'):
            raise ValidationError({'status': 'status must be absent, late, excused, partial or present.'})
        allowed = _scoped_section_ids(request, org)
        section_id = request.query_params.get('section')
        period = None
        period_id = request.query_params.get('period')
        mode = am.get_mode(org)
        if period_id:
            from timetable.models import Period
            try:
                period = Period.all_objects.filter(organization=org, id=period_id).first()
            except Exception:
                period = None
            if period is None:
                raise ValidationError({'period': 'Period not found.'})
            if mode == am.DAILY:
                raise ValidationError({'period': am.DAILY_MODE_PERIOD_ERROR})

        qs = _org_attendance(org).filter(date=date)
        if section_id:
            section = _org_section(org, section_id)
            if allowed is not None and section.id not in allowed:
                raise PermissionDenied('You do not teach this section.')
            qs = qs.filter(section=section)
        elif allowed is not None:
            qs = qs.filter(section_id__in=allowed)
        grade = request.query_params.get('grade')
        if grade:
            qs = qs.filter(section__grade_id=grade) if len(grade) > 8 else qs.filter(section__grade__number=grade)

        rows = []
        if period is not None:
            for a in qs.filter(period=period, status=wanted).select_related('student', 'section__grade') \
                    .order_by('section__grade__number', 'section__name', 'student__roll_number'):
                rows.append(self._row(a.student, a.section, period, a.status, a.remarks))
        else:
            recs = am.day_records(qs, org, extra=('remarks',))
            hit = [r for r in recs if r['status'] == wanted]
            students = {s.id: s for s in Student.objects.filter(id__in={r['student_id'] for r in hit})}
            sections = {s.id: s for s in Section.objects.filter(id__in={r['section_id'] for r in hit}).select_related('grade')}
            for r in sorted(hit, key=lambda r: (str(sections[r['section_id']].full_name), students[r['student_id']].roll_number or '')):
                rows.append(self._row(students[r['student_id']], sections.get(r['section_id']), None,
                                      r['status'], r.get('remarks') or ''))
        from student_leave.services import covered_student_ids
        on_leave_ids = covered_student_ids(org, date, [r['student_id'] for r in rows])
        for r in rows:
            r['on_leave'] = r['student_id'] in on_leave_ids
        if request.query_params.get('format') == 'csv':
            response = HttpResponse(content_type='text/csv')
            response['Content-Disposition'] = f'attachment; filename="absentees_{date.isoformat()}.csv"'
            w = csv.writer(response)
            w.writerow(['Student ID', 'Name', 'Admission No', 'Section', 'Period', 'Status', 'Remarks'])
            for r in rows:
                w.writerow([_csv_cell(r['student_id']), _csv_cell(r['name']), _csv_cell(r['admission_number']),
                            _csv_cell(r['section']), _csv_cell(r['period_name']), _csv_cell(r['status']),
                            _csv_cell(r['remarks'])])
            return response
        return Response({'mode': mode, 'date': date.isoformat(), 'count': len(rows), 'results': rows})

    @staticmethod
    def _row(student, section, period, status, remarks):
        return {
            'student_id': str(student.id), 'name': student.full_name,
            'admission_number': student.admission_number,
            'section': section.full_name if section else '',
            'period': str(period.id) if period else None,
            'period_name': period.name if period else None,
            'status': status, 'remarks': remarks,
        }


# --------------------------------------------------------------------------- chronic absence

class ChronicAbsenceView(APIView):
    permission_classes = [IsStaffOrAdmin]

    def get(self, request):
        org = require_organization(request)
        start, end = _range(request)
        settings_row = am.get_attendance_settings(org)
        try:
            threshold = float(request.query_params.get('threshold_percent') or settings_row.low_attendance_threshold)
            min_days = int(request.query_params.get('min_days') or 10)
            if not math.isfinite(threshold):
                raise ValueError('not finite')
        except ValueError:
            raise ValidationError({'detail': 'threshold_percent and min_days must be numbers.'})

        profile = getattr(request.user, 'profile', None)
        section_filter = None
        if not _is_admin(request):
            mine = set(Section.objects.filter(
                academic_year__organization=org, class_teacher=profile).values_list('id', flat=True)) if profile else set()
            section_filter = mine
        if request.query_params.get('section'):
            section = _org_section(org, request.query_params['section'])
            if section_filter is not None and section.id not in section_filter:
                raise PermissionDenied('Only the class teacher or an admin can see this class.')
            section_filter = {section.id}
        qs = _org_attendance(org).filter(date__gte=start, date__lte=end, student__status='active')
        if section_filter is not None:
            qs = qs.filter(student__current_section_id__in=section_filter)
        recs = am.day_records(qs, org)
        per_student = defaultdict(list)
        for r in recs:
            per_student[r['student_id']].append(r)
        students = {s.id: s for s in Student.objects.filter(id__in=list(per_student)).select_related('current_section__grade')}
        results = []
        for sid, days in per_student.items():
            recorded = len(days)
            if recorded < min_days:
                continue
            present = sum(1 for d in days if am.is_present(d))
            pct = am.percentage(present, recorded)
            if pct >= threshold:
                continue
            days.sort(key=lambda d: d['date'])
            run = 0
            for d in reversed(days):
                if d['status'] != 'absent':
                    break
                run += 1
            s = students[sid]
            sec = s.current_section
            results.append({
                'student': {'id': str(s.id), 'name': s.full_name, 'admission_number': s.admission_number},
                'section': {'id': str(sec.id), 'name': sec.full_name} if sec else None,
                'student_id': str(s.id), 'student_name': s.full_name,
                'section_id': str(sec.id) if sec else None, 'section_name': sec.full_name if sec else '',
                'percentage': pct, 'days_present': present,
                'days_absent': sum(1 for d in days if d['status'] == 'absent'),
                'days_recorded': recorded, 'consecutive_absent_days': run,
            })
        results.sort(key=lambda r: (r['percentage'], r['student_name']))
        return Response({'mode': settings_row.mode, 'from': start.isoformat(), 'to': end.isoformat(),
                         'threshold_percent': threshold, 'min_days': min_days,
                         'count': len(results), 'results': results})
