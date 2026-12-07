"""
Configurable attendance mode: once a day ('daily') or period by period ('period').

DAY-STATUS RULE (the single definition, used by every reader):

    derive_day_status(statuses, threshold) takes the statuses of every mark a
    student has on one date (one for a daily record, one per marked period in
    period mode) and returns {status, present_periods, total_periods}.

    * no marks                                   -> 'no_record'
    * 'present_periods' = marks that are present or late
    * share = present_periods / total_periods * 100
    * present_periods == 0                       -> 'absent' (or 'excused' when every mark is excused)
    * share >= threshold                         -> 'present', or 'late' when any mark is 'late'
    * otherwise (some present, below threshold)  -> 'partial'

    threshold = AttendanceSettings.daily_present_threshold_percent (default 50).
    Excused marks count as marked-but-not-present, as they always have.
    A single daily record therefore maps to itself: present->present, absent->absent,
    late->late, excused->excused.

    If a student has both period marks and a daily (period NULL) mark on the same date
    (possible only when the mode was switched that day) the period marks win.
"""
from collections import defaultdict
from datetime import timedelta

from django.utils import timezone

DAILY = 'daily'
PERIOD = 'period'
MODES = (DAILY, PERIOD)
DEFAULT_THRESHOLD = 50
PRESENT_LIKE = ('present', 'late')
BACKDATE_EXEMPT_ROLES = ('school_admin', 'super_admin')
SUBSTITUTION_ACTIVE = ('approved', 'completed')

MODE_SWITCH_WARNING = ('Earlier records keep their original style; new records follow the new mode')
DAILY_MODE_PERIOD_ERROR = 'This school marks attendance once a day. Do not send a period.'
PERIOD_REQUIRED_ERROR = 'This school marks attendance period by period. A period is required.'


# --------------------------------------------------------------------------- settings

def get_attendance_settings(organization, create=True):
    from .models import AttendanceSettings
    if organization is None:
        return None
    row = AttendanceSettings.all_objects.filter(organization=organization).first()
    if row is None and create:
        row = AttendanceSettings.all_objects.create(organization=organization)
    return row


def get_mode(organization):
    row = get_attendance_settings(organization, create=False)
    return row.mode if row else DAILY


def get_threshold(organization):
    row = get_attendance_settings(organization, create=False)
    return row.daily_present_threshold_percent if row else DEFAULT_THRESHOLD


# --------------------------------------------------------------------------- derivation

def derive_day_status(statuses, threshold=DEFAULT_THRESHOLD):
    """See module docstring. `statuses` is an iterable of status strings for ONE student-day."""
    statuses = list(statuses)
    total = len(statuses)
    if total == 0:
        return {'status': 'no_record', 'present_periods': 0, 'total_periods': 0}
    present = sum(1 for s in statuses if s in PRESENT_LIKE)
    if present == 0:
        status = 'excused' if all(s == 'excused' for s in statuses) else 'absent'
    elif present * 100 >= threshold * total:
        status = 'late' if 'late' in statuses else 'present'
    else:
        status = 'partial'
    return {'status': status, 'present_periods': present, 'total_periods': total}


def collapse_days(rows, threshold=DEFAULT_THRESHOLD):
    """
    rows: iterable of dicts with student_id, date, status, period_id (+ any other keys, e.g.
    section_id). Returns one dict per (student, date): the first row's extra keys, with
    status/present_periods/total_periods derived and `periods` = [{period_id, status}].
    """
    groups = defaultdict(list)
    for r in rows:
        groups[(r['student_id'], r['date'])].append(r)
    out = []
    for (_sid, _d), items in groups.items():
        period_rows = [i for i in items if i.get('period_id') is not None]
        used = period_rows or items
        derived = derive_day_status([i['status'] for i in used], threshold)
        rec = dict(used[0])
        rec.update(derived)
        rec['periods'] = [{'period_id': i['period_id'], 'status': i['status']} for i in period_rows]
        out.append(rec)
    return out


ROW_FIELDS = ('student_id', 'section_id', 'date', 'status', 'period_id')


def day_records(queryset, organization, extra=()):
    """One derived record per student-day for an Attendance queryset."""
    rows = queryset.values(*ROW_FIELDS, *extra)
    return collapse_days(rows, get_threshold(organization))


def day_objects(queryset, organization, newest_first=False, limit=None):
    """Derived student-days as attribute objects (date, status, student_id, section_id, ...)."""
    from types import SimpleNamespace
    objs = [SimpleNamespace(**r) for r in day_records(queryset, organization)]
    objs.sort(key=lambda o: o.date, reverse=newest_first)
    return objs[:limit] if limit else objs


def count_statuses(records):
    out = defaultdict(int)
    for r in records:
        out[r['status'] if isinstance(r, dict) else r.status] += 1
    return out


def is_present(rec):
    return rec['status'] in PRESENT_LIKE


def percentage(present, total):
    return round(present / total * 100, 2) if total else 0


# --------------------------------------------------------------------------- timetable helpers

def school_template_ids(organization):
    """Default active timetable templates of the school; all active ones when none is default."""
    from timetable.models import TimetableTemplate
    base = TimetableTemplate.objects.filter(academic_year__organization=organization, is_active=True)
    ids = list(base.filter(is_default=True).values_list('id', flat=True))
    return ids or list(base.values_list('id', flat=True))


def scheduled_entries(organization, date, section_ids=None, teacher_user=None):
    """Active regular-period timetable entries of the school on `date`'s weekday."""
    from timetable.models import TimetableEntry
    qs = TimetableEntry.objects.filter(
        template_id__in=school_template_ids(organization), is_active=True,
        day_of_week=date.weekday(), period__period_type='regular', period__is_active=True,
    ).select_related('section__grade', 'subject', 'period', 'teacher__user')
    if section_ids is not None:
        qs = qs.filter(section_id__in=section_ids)
    if teacher_user is not None:
        qs = qs.filter(teacher__user=teacher_user)
    return qs


def scheduled_period_ids_by_section(organization, date, section_ids):
    out = defaultdict(set)
    for sec_id, per_id in scheduled_entries(organization, date, section_ids).values_list('section_id', 'period_id'):
        out[sec_id].add(per_id)
    return out


def teacher_section_ids(organization, profile):
    """Sections a teacher teaches: class teacher, subject teacher assignment, or timetable entry."""
    from .models import Section, SubjectTeacher
    ids = set(Section.objects.filter(
        academic_year__organization=organization, class_teacher=profile).values_list('id', flat=True))
    ids |= set(SubjectTeacher.objects.filter(
        teacher=profile, section__academic_year__organization=organization,
    ).values_list('section_id', flat=True))
    from timetable.models import TimetableEntry
    ids |= set(TimetableEntry.objects.filter(
        template__academic_year__organization=organization, teacher__user=profile.user,
    ).values_list('section_id', flat=True))
    return ids


def teacher_may_mark_period(organization, user, profile, section, period, date):
    """Own timetable period (not substituted out), approved substitute, or class teacher."""
    from timetable.models import SubstitutionEntry
    if profile is not None and section.class_teacher_id == profile.id:
        return True
    entries = list(scheduled_entries(organization, date, [section.id]).filter(period=period))
    subs = SubstitutionEntry.objects.filter(
        original_entry__in=[e.id for e in entries], date=date, status__in=SUBSTITUTION_ACTIVE,
    ).select_related('substitute_teacher')
    sub_by_entry = {s.original_entry_id: s for s in subs}
    for e in entries:
        sub = sub_by_entry.get(e.id)
        if sub is not None:
            if sub.substitute_teacher.user_id == user.id:
                return True
        elif e.teacher_id and e.teacher.user_id == user.id:
            return True
    return False


# --------------------------------------------------------------------------- marking validation

def check_backdating(settings_row, date, role):
    """Error string, or None. School admins are exempt."""
    if role in BACKDATE_EXEMPT_ROLES or settings_row is None:
        return None
    today = timezone.localdate()
    if date >= today:
        return None
    if not settings_row.allow_backdated_entry:
        return 'Back-dated attendance entry is turned off for this school.'
    if (today - date).days > settings_row.max_backdated_days:
        return f'Attendance can only be entered up to {settings_row.max_backdated_days} days back.'
    return None


def resolve_marking_period(request, organization, section, date, period_id):
    """
    Validate the mode / period / teacher rules for a marking request.
    Returns (period_or_None, error_message_or_None, http_status).
    """
    from accounts.permissions import get_role
    from timetable.models import Period
    settings_row = get_attendance_settings(organization)
    role = get_role(request.user)

    err = check_backdating(settings_row, date, role)
    if err:
        return None, err, 400

    if settings_row.mode == DAILY:
        if period_id not in (None, ''):
            return None, DAILY_MODE_PERIOD_ERROR, 400
        return None, None, 200

    if period_id in (None, ''):
        return None, PERIOD_REQUIRED_ERROR, 400
    try:
        period = Period.all_objects.filter(organization=organization, id=period_id).first()
    except Exception:
        period = None
    if period is None:
        return None, 'Period not found in this school.', 400
    if role not in BACKDATE_EXEMPT_ROLES:
        profile = getattr(request.user, 'profile', None)
        if not teacher_may_mark_period(organization, request.user, profile, section, period, date):
            return None, 'You can only mark attendance for your own periods, periods you substitute, or your class.', 403
    return period, None, 200
