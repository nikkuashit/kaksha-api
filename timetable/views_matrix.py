"""
Teacher-by-period matrix: who teaches what in each period, who is free, and where one teacher is in two places.

    GET /timetable/matrix/?template=<id>&day=0-6&date=YYYY-MM-DD      one day (default: today, school time zone)
    GET /timetable/matrix/?template=<id>&week=1                       the whole week (no substitutions applied)

Teachers and school admins only. One pass over the day's entries, grouped in Python. An approved or completed
substitution moves the lesson to the covering teacher for that date (same rule as attendance marking); the original
teacher shows as free, and the cell says who covers. A teacher in two sections at the same time is a clash: reported,
never blocked (nothing here changes the timetable).
"""
import datetime
from collections import defaultdict
from zoneinfo import ZoneInfo

from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsStaffOrAdmin
from academics.attendance_modes import SUBSTITUTION_ACTIVE
from tenants.mixins import require_organization, scope_by_organization
from tenants.permissions import HasFeature, IsSameTenant

from .models import Period, SubstitutionEntry, TimetableEntry, TimetableTemplate

DAY_NAMES = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')


def school_now(organization):
    """Now in the school's own time zone (the server runs in UTC)."""
    try:
        zone = ZoneInfo(getattr(organization, 'timezone', None) or 'Asia/Kolkata')
    except Exception:
        zone = ZoneInfo('Asia/Kolkata')
    return timezone.now().astimezone(zone)


def _template(request, organization, template_id):
    base = TimetableTemplate.objects.filter(academic_year__organization=organization, is_active=True)
    if template_id:
        try:
            return base.filter(pk=template_id).first()
        except Exception:
            return None
    return base.filter(is_default=True).order_by('-academic_year__start_date').first() or base.order_by('-academic_year__start_date').first()


def _cell(entry, **extra):
    return {'entry_id': str(entry.pk), 'section': entry.section.full_name, 'section_id': str(entry.section_id),
            'subject': entry.subject.name if entry.subject_id else '',
            'room': entry.room or entry.section.room_number or '', **extra}


class MatrixView(APIView):
    permission_classes = [IsAuthenticated, IsSameTenant, HasFeature, IsStaffOrAdmin]
    required_feature = 'timetable'

    def get(self, request):
        org = require_organization(request)
        p = request.query_params
        now = school_now(org)
        week = str(p.get('week', '')).lower() in ('1', 'true', 'yes')
        try:
            on = datetime.date.fromisoformat(p['date']) if p.get('date') else now.date()
        except ValueError:
            return Response({'detail': 'date must be YYYY-MM-DD.'}, status=400)
        try:
            day = int(p['day']) if p.get('day') not in (None, '') else on.weekday()
        except ValueError:
            return Response({'detail': 'day must be 0 (Monday) to 6 (Sunday).'}, status=400)
        if not 0 <= day <= 6:
            return Response({'detail': 'day must be 0 (Monday) to 6 (Sunday).'}, status=400)
        template = _template(request, org, p.get('template'))
        periods = list(scope_by_organization(Period.objects.filter(is_active=True), request).order_by('display_order', 'start_time'))
        period_rows = [{'id': str(x.pk), 'name': x.name, 'start': x.start_time.strftime('%H:%M'),
                        'end': x.end_time.strftime('%H:%M'), 'type': x.period_type} for x in periods]
        if template is None:
            return Response({'template': None, 'day': day, 'day_name': DAY_NAMES[day], 'date': on.isoformat(), 'week': week,
                             'periods': period_rows, 'teachers': [], 'clashes': [], 'unassigned': [], 'free_by_period': {}})

        entries = TimetableEntry.objects.filter(template=template, is_active=True, period__is_active=True,
                                                period__period_type='regular')
        if not week:
            entries = entries.filter(day_of_week=day)
        entries = list(entries.select_related('section__grade', 'subject', 'period', 'teacher__user'))

        # Who covers whom on this date (day view only: a week has no single date)
        cover = {}
        if not week:
            subs = SubstitutionEntry.objects.filter(
                original_entry_id__in=[e.pk for e in entries], date=on, status__in=SUBSTITUTION_ACTIVE
            ).select_related('substitute_teacher__user')
            cover = {s.original_entry_id: s.substitute_teacher for s in subs}

        teachers = {}                                   # id -> {'obj', 'cells': {key: [cell, ...]}}
        unassigned = []

        def row(emp):
            return teachers.setdefault(emp.pk, {'obj': emp, 'cells': defaultdict(list)})

        for e in entries:
            key = f'{e.day_of_week}:{e.period_id}' if week else str(e.period_id)
            substitute = cover.get(e.pk)
            if substitute is not None:
                if e.teacher_id:
                    row(e.teacher)['cells'][key].append(_cell(e, covered_by=substitute.full_name, free=True))
                row(substitute)['cells'][key].append(_cell(e, covering_for=e.teacher.full_name if e.teacher_id else ''))
            elif e.teacher_id:
                row(e.teacher)['cells'][key].append(_cell(e))
            else:
                unassigned.append({**_cell(e), 'period_id': str(e.period_id), 'day': e.day_of_week})

        regular = [x for x in periods if x.period_type == 'regular']
        slots = [f'{d}:{x.pk}' for d in range(7) for x in regular if any(e.day_of_week == d for e in entries)] if week \
            else [str(x.pk) for x in regular]
        out, clashes = [], []
        for emp_id, info in teachers.items():
            emp, cells = info['obj'], info['cells']
            teaching = {k: v for k, v in cells.items() if any(not c.get('free') for c in v)}
            shown = {}
            for k, v in cells.items():
                real = [c for c in v if not c.get('free')]
                shown[k] = real[0] if real else v[0]
                shown[k]['clash'] = len(real) > 1
                if len(real) > 1:
                    d, _, pid = k.rpartition(':') if week else (str(day), '', k)
                    clashes.append({'teacher_id': str(emp.pk), 'teacher': emp.full_name, 'day': int(d), 'period_id': pid,
                                    'sections': sorted({c['section'] for c in real})})
            out.append({'id': str(emp.pk), 'name': emp.full_name, 'employee_code': emp.employee_code,
                        'load': len(teaching), 'free_periods': len([s for s in slots if s not in teaching]), 'cells': shown})
        out.sort(key=lambda t: t['name'].lower())
        free_by_period = {}
        if not week:
            for pid in slots:
                free_by_period[pid] = [t['name'] for t in out if not t['cells'].get(pid) or t['cells'][pid].get('free')]
        return Response({'template': {'id': str(template.pk), 'name': template.name}, 'day': day, 'day_name': DAY_NAMES[day],
                         'date': on.isoformat(), 'week': week, 'periods': period_rows, 'teachers': out,
                         'clashes': clashes, 'unassigned': unassigned, 'free_by_period': free_by_period})
