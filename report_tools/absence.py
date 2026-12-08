"""
Absentee and chronic-absence report.

Day status comes ONLY from academics.attendance_modes (derive_day_status via day_records), so a
student-day is the same thing in daily and period mode:

    absent    -> an absence day
    present / late -> an attended day
    partial   -> counted as marked but neither attended nor absent
    excused   -> marked, excused: not an absence, left out of the attendance percentage
    no_record -> never appears (nothing was marked)

Definitions
* marked_days        derived days with a mark (all statuses above)
* attendance_percent (present + late) / (marked_days - excused_days) * 100
* absent_percent     absent / (marked_days - excused_days) * 100
* streak             run of consecutive MARKED days of that student that are all 'absent'
                     (days nobody marked, weekends and holidays, do not break a run)
* chronic            marked_days >= min_marked_days AND (absent_percent >= chronic_percent
                     OR absent_days >= chronic_days); a rule set to 0 is switched off.
"""
import math
import uuid
from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db import IntegrityError, transaction

from academics import attendance_modes as am
from academics.models import Attendance, Student

from .models import AbsenceReportSettings

DEFAULT_PERCENT = Decimal('10')
DEFAULT_DAYS = 15
DEFAULT_MIN_DAYS = 5
MAX_RANGE_DAYS = 400


class ReportParamError(ValueError):
    pass


def get_settings(org, create=False):
    """The school's row; an unsaved defaults row when none exists (reads never write)."""
    row = AbsenceReportSettings.all_objects.filter(organization=org).first()
    if row is None:
        row = AbsenceReportSettings(organization=org)
        if create:
            # two first PUTs at once: the unique constraint makes the loser fail, so it re-reads the winner's row
            try:
                with transaction.atomic():
                    row.save()
            except IntegrityError:
                row = AbsenceReportSettings.all_objects.get(organization=org)
    return row


def _parse_date(value, name):
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        raise ReportParamError(f'{name} must be a date (YYYY-MM-DD)')


def _num(value, name, cast, lo, hi):
    try:
        out = cast(value)
        if isinstance(out, (Decimal, float)) and not math.isfinite(out):
            raise ValueError('not finite')  # NaN / Infinity
        if out < lo or out > hi:
            raise ReportParamError(f'{name} must be between {lo} and {hi}')
    except ReportParamError:
        raise
    except (TypeError, ValueError, ArithmeticError):
        raise ReportParamError(f'{name} must be a number')
    return out


def _uuid(value, name):
    if not value:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise ReportParamError(f'{name} must be a valid id')


def resolve_params(org, params, today=None):
    """Validate query/body params -> clean dict. Thresholds default to the school setting."""
    today = today or date.today()
    row = get_settings(org)
    end = _parse_date(params.get('date_to'), 'date_to') if params.get('date_to') else today
    start = _parse_date(params.get('date_from'), 'date_from') if params.get('date_from') else end - timedelta(days=29)
    if start > end:
        raise ReportParamError('date_from must not be after date_to')
    if (end - start).days > MAX_RANGE_DAYS:
        raise ReportParamError(f'The date range can be at most {MAX_RANGE_DAYS} days')

    def pick(key, default, cast, lo, hi):
        v = params.get(key)
        return default if v in (None, '') else _num(v, key, cast, lo, hi)

    return {
        'date_from': start, 'date_to': end,
        'section': _uuid(params.get('section'), 'section'),
        'grade': _uuid(params.get('grade'), 'grade'),
        'threshold_percent': pick('threshold_percent', row.chronic_percent, Decimal, 0, 100),
        'threshold_days': pick('threshold_days', row.chronic_days, int, 0, 1000),
        'min_days': pick('min_days', row.min_marked_days, int, 0, 1000),
        'chronic_only': str(params.get('chronic_only', '')).lower() in ('1', 'true', 'yes'),
    }


def students_in_scope(org, p):
    qs = Student.objects.filter(organization=org, status='active').select_related('current_section__grade')
    if p.get('section'):
        qs = qs.filter(current_section_id=p['section'])
    if p.get('grade'):
        qs = qs.filter(current_section__grade_id=p['grade'])
    return qs


def _streaks(days):
    """days: [(date, status)] sorted. -> (longest, longest_from, longest_to, current)"""
    longest = cur = 0
    best_from = best_to = run_from = None
    for d, st in days:
        if st == 'absent':
            if cur == 0:
                run_from = d
            cur += 1
            if cur > longest:
                longest, best_from, best_to = cur, run_from, d
        else:
            cur = 0
    return longest, best_from, best_to, cur


def is_chronic(marked, absent, excused, percent, days, min_days):
    if marked < min_days or marked == 0:
        return False
    denom = marked - excused
    pct_absent = (absent / denom * 100) if denom > 0 else 0
    return bool((percent and absent and pct_absent >= float(percent)) or (days and absent >= days))


def compute(org, p, with_mode=True):
    students = list(students_in_scope(org, p))
    by_id = {s.id: s for s in students}
    qs = Attendance.objects.filter(
        student_id__in=list(by_id), date__gte=p['date_from'], date__lte=p['date_to'])
    per = {}
    for rec in am.day_records(qs, org):
        per.setdefault(rec['student_id'], []).append((rec['date'], rec['status']))

    rows = []
    for sid, student in by_id.items():
        days = sorted(per.get(sid, []))
        marked = len(days)
        counts = {k: 0 for k in ('present', 'late', 'absent', 'excused', 'partial')}
        for _, st in days:
            if st in counts:
                counts[st] += 1
        attended = counts['present'] + counts['late']
        denom = marked - counts['excused']
        longest, s_from, s_to, current = _streaks(days)
        chronic = is_chronic(marked, counts['absent'], counts['excused'],
                             p['threshold_percent'], p['threshold_days'], p['min_days'])
        sec = student.current_section
        rows.append({
            'student_id': str(sid),
            'admission_number': student.admission_number,
            'name': student.full_name,
            'section': sec.full_name if sec else '',
            'marked_days': marked,
            'present_days': attended,
            'absent_days': counts['absent'],
            'partial_days': counts['partial'],
            'excused_days': counts['excused'],
            'attendance_percent': round(attended / denom * 100, 1) if denom > 0 else None,
            'absent_percent': round(counts['absent'] / denom * 100, 1) if denom > 0 else None,
            'longest_streak': longest,
            'longest_streak_from': s_from.isoformat() if s_from else '',
            'longest_streak_to': s_to.isoformat() if s_to else '',
            'current_streak': current,
            'is_chronic': chronic,
        })
    rows.sort(key=lambda r: (-r['absent_days'], r['name']))
    chronic_rows = [r for r in rows if r['is_chronic']]
    with_data = [r for r in rows if r['marked_days']]
    avg = None
    if with_data:
        vals = [r['attendance_percent'] for r in with_data if r['attendance_percent'] is not None]
        avg = round(sum(vals) / len(vals), 1) if vals else None
    return {
        'mode': am.get_mode(org) if with_mode else None,
        'date_from': p['date_from'].isoformat(),
        'date_to': p['date_to'].isoformat(),
        'threshold': {
            'percent': float(p['threshold_percent']), 'days': p['threshold_days'], 'min_days': p['min_days'],
        },
        'summary': {
            'students': len(rows), 'students_with_marks': len(with_data),
            'chronic_count': len(chronic_rows), 'average_attendance_percent': avg,
            'total_absent_days': sum(r['absent_days'] for r in rows),
        },
        'chronic_students': chronic_rows,
        'results': chronic_rows if p['chronic_only'] else rows,
    }


EXPORT_COLUMNS = [
    ('admission_number', 'Admission no'), ('name', 'Student'), ('section', 'Class'),
    ('marked_days', 'Marked days'), ('present_days', 'Present days'), ('absent_days', 'Absent days'),
    ('excused_days', 'Excused days'), ('attendance_percent', 'Attendance %'), ('absent_percent', 'Absent %'),
    ('longest_streak', 'Longest absence streak'), ('longest_streak_from', 'Streak from'),
    ('longest_streak_to', 'Streak to'), ('current_streak', 'Current streak'), ('chronic', 'Chronic'),
]


def export_table(org, p):
    data = compute(org, p)
    rows = []
    for r in data['results']:
        row = dict(r)
        row['chronic'] = 'Yes' if r['is_chronic'] else 'No'
        rows.append([row[k] for k, _ in EXPORT_COLUMNS])
    title = f"Absentee report {data['date_from']} to {data['date_to']}"
    return title, [lbl for _, lbl in EXPORT_COLUMNS], rows


# ---------------------------------------------------------------- Today banner / student flag

def chronic_summary(org, today=None, top=5):
    """Chronic students over the school's lookback window (cached 10 minutes)."""
    today = today or date.today()
    row = get_settings(org)
    key = f'chronic-summary:{org.id}:{today.isoformat()}:{row.updated_at.timestamp() if row.updated_at else 0}'
    hit = cache.get(key)
    if hit is not None:
        return hit
    p = {
        'date_from': today - timedelta(days=max(row.lookback_days, 1) - 1), 'date_to': today,
        'section': None, 'grade': None, 'chronic_only': True,
        'threshold_percent': row.chronic_percent, 'threshold_days': row.chronic_days, 'min_days': row.min_marked_days,
    }
    data = compute(org, p, with_mode=False)
    out = {
        'count': data['summary']['chronic_count'],
        'window_days': row.lookback_days,
        'date_from': data['date_from'], 'date_to': data['date_to'],
        'top': [{'student_id': r['student_id'], 'name': r['name'], 'section': r['section'],
                 'absent_days': r['absent_days'], 'absent_percent': r['absent_percent'],
                 'current_streak': r['current_streak']} for r in data['chronic_students'][:top]],
    }
    cache.set(key, out, 600)
    return out


def student_flag(org, student, today=None):
    today = today or date.today()
    row = get_settings(org)
    p = {
        'date_from': today - timedelta(days=max(row.lookback_days, 1) - 1), 'date_to': today,
        'section': None, 'grade': None, 'chronic_only': False,
        'threshold_percent': row.chronic_percent, 'threshold_days': row.chronic_days, 'min_days': row.min_marked_days,
    }
    qs = Attendance.objects.filter(student=student, date__gte=p['date_from'], date__lte=today)
    days = sorted((r['date'], r['status']) for r in am.day_records(qs, org))
    counts = {k: sum(1 for _, s in days if s == k) for k in ('absent', 'excused', 'present', 'late')}
    longest, _, _, current = _streaks(days)
    return {
        'chronic': is_chronic(len(days), counts['absent'], counts['excused'], p['threshold_percent'],
                              p['threshold_days'], p['min_days']),
        'window_days': row.lookback_days, 'marked_days': len(days), 'absent_days': counts['absent'],
        'current_streak': current, 'longest_streak': longest,
    }
