"""
"Where is this student now?" for the gate and the office.

    GET /academics/students/<id>/locate/

Answers from the timetable and today's records, in the school's own time zone: which period it is, which lesson the
student's section has then (with the covering teacher when one is substituting), whether the student was marked present
today (and in this period), on approved leave, or on a school bus right now, and the safety alerts staff must see.
Staff-side only: a parent or student never gets this. Each lookup is written to the audit log (who looked, not what
they saw). Nothing here changes any data.
"""
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import CLERK, COUNSELLOR, STAFF_ROLES, get_role
from tenants.audit import record_audit
from tenants.features import effective_features
from tenants.permissions import IsSameTenant

from .attendance_modes import SUBSTITUTION_ACTIVE, day_records, scheduled_entries
from .models import Attendance
from .views_guardians import build_alerts, get_student_or_404


class LocateAccess(BasePermission):
    """School administrators and teachers, plus the office (clerk) and counsellors."""
    message = 'You are not allowed to look up where a student is.'

    def has_permission(self, request, view):
        return get_role(request.user) in tuple(STAFF_ROLES) + (CLERK, COUNSELLOR)


def _hm(t):
    return t.strftime('%H:%M')


def _period_at(periods, t):
    """(period or None, kind). kind: the period's type, or before_school / between_periods / after_school."""
    for p in periods:
        if p.start_time <= t < p.end_time:
            return p, p.period_type
    if not periods:
        return None, 'no_timetable'
    if t < periods[0].start_time:
        return None, 'before_school'
    if t >= periods[-1].end_time:
        return None, 'after_school'
    return None, 'between_periods'


class StudentLocateView(APIView):
    permission_classes = [IsAuthenticated, IsSameTenant, LocateAccess]

    def get(self, request, student_id):
        from timetable.models import Period, SubstitutionEntry
        from timetable.views_matrix import school_now
        from student_leave.services import covered_student_ids

        student = get_student_or_404(request, student_id)
        org = student.organization
        section = student.current_section
        now = school_now(org)
        today, t = now.date(), now.time()
        record_audit(request, org, 'locate', student, extra={'student_id': str(student.pk)})

        periods = list(Period.all_objects.filter(organization=org, is_active=True).order_by('display_order', 'start_time'))
        period, kind = _period_at(periods, t)
        any_class_today = scheduled_entries(org, today).exists()
        if periods and not any_class_today:
            kind, period = 'holiday_or_weekend', None

        home_room = (section.room_number if section else '') or ''
        expected = {'section': section.full_name if section else '', 'subject': '', 'teacher': '', 'room': home_room, 'note': ''}
        if section is not None and kind == 'regular' and period is not None:
            entry = scheduled_entries(org, today, [section.id]).filter(period=period).first()
            if entry is None:
                expected['note'] = 'free period'
            else:
                sub = SubstitutionEntry.objects.filter(
                    original_entry=entry, date=today, status__in=SUBSTITUTION_ACTIVE).select_related('substitute_teacher__user').first()
                teacher = sub.substitute_teacher if sub is not None else entry.teacher
                expected.update(subject=entry.subject.name if entry.subject_id else '',
                                teacher=teacher.full_name if teacher is not None else '',
                                room=entry.room or home_room, note='substitute teacher' if sub is not None else '')

        rows = Attendance.objects.filter(student=student, date=today)
        records = day_records(rows, org)
        period_row = rows.filter(period=period).first() if period is not None else None
        on_leave = str(student.pk) in covered_student_ids(org, today, [student.pk])
        attendance = {'today_status': records[0]['status'] if records else 'not_marked',
                      'period_status': period_row.status if period_row is not None else None, 'on_leave': on_leave}

        bus = None
        if effective_features(org).get('transport'):
            from transport.models import StudentBoardingLog
            last = (StudentBoardingLog.objects.filter(student=student, trip__date=today)
                    .select_related('trip__route').order_by('boarding_time', 'created_at').last())
            bus = {'on_bus': bool(last and last.boarding_status == 'boarded' and last.trip.status == 'in_progress'),
                   'last_status': last.boarding_status if last else None,
                   'route': last.trip.route.name if last else '', 'trip_type': last.trip.trip_type if last else ''}

        alerts = [{'severity': a['severity'], 'title': a['title'], 'summary': a['summary']}
                  for a in build_alerts(request.user, student)]
        return Response({
            'student': {'id': str(student.pk), 'name': student.full_name, 'admission_number': student.admission_number,
                        'section': section.full_name if section else ''},
            'now': {'local_time': _hm(t), 'date': today.isoformat(), 'weekday': today.weekday(), 'timezone': str(now.tzinfo),
                    'kind': kind, 'period': ({'name': period.name, 'start': _hm(period.start_time), 'end': _hm(period.end_time)}
                                             if period is not None else None)},
            'expected': expected, 'attendance': attendance, 'bus': bus, 'alerts': alerts,
            'summary': _sentence(student, section, kind, period, expected, attendance, bus),
        })


def _sentence(student, section, kind, period, expected, attendance, bus):
    name = student.full_name
    if section is None:
        where = f'{name} is not in a section yet.'
    elif kind == 'regular' and expected['note'] == 'free period':
        where = f'{name} has a free period ({period.name}); the home room is {expected["room"] or "not set"}.'
    elif kind == 'regular':
        bits = [expected['subject'] or 'a lesson', f"in {expected['section']}"]
        if expected['room']:
            bits.append(f"room {expected['room']}")
        if expected['teacher']:
            bits.append(f"with {expected['teacher']}")
        where = f'{name} should be in {" ".join(bits)} ({period.name}, {_hm(period.start_time)} to {_hm(period.end_time)}).'
    else:
        reason = {'break': 'break', 'lunch': 'lunch', 'assembly': 'assembly', 'before_school': 'before school hours',
                  'after_school': 'after school hours', 'between_periods': 'between periods',
                  'holiday_or_weekend': 'no classes today', 'no_timetable': 'no timetable is set up'}.get(kind, kind)
        where = f'{name}: {reason}. The home room is {expected["room"] or "not set"} ({expected["section"]}).'
    marked = {'present': 'Marked present today.', 'late': 'Marked late today.', 'absent': 'Marked ABSENT today.',
              'excused': 'Absent with an excuse today.', 'partial': 'Present for part of today.',
              'not_marked': 'Attendance not marked yet today.', 'no_record': 'Attendance not marked yet today.'}
    parts = [where, marked.get(attendance['today_status'], '')]
    if attendance['on_leave']:
        parts.append('On approved leave today.')
    if bus and bus['on_bus']:
        parts.append(f"On the school bus right now ({bus['route']}).")
    return ' '.join(p for p in parts if p)
