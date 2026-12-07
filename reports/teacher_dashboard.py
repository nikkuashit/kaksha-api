"""
Teacher dashboard payload builders (used by DashboardViewSet.teacher_dashboard).

Everything is derived from the logged-in teacher's own data and is tenant
scoped through the request's school:

* "pairs"      = (section, subject) the teacher teaches: active SubjectTeacher
                 rows plus the teacher's timetable entries in the default
                 template.
* schedule     = today's timetable periods of the teacher's EmployeeProfile,
                 plus approved/completed substitutions assigned to them today,
                 minus periods they were substituted out of.
* tasks        = pending work: attendance not yet marked for a section taught
                 today, exam marks not fully entered, pending substitutions.
* exams        = exams (section-specific or whole-grade) of the teacher's
                 pairs, with how many marks are entered per section.
* performance  = average % and pass rate over the latest PUBLISHED exam of each
                 of the teacher's (section, subject) pairs.
"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Q
from django.utils import timezone

from tenants.mixins import scope_by_organization

PASS_PERCENTAGE = Decimal('40')
UPCOMING_EXAM_DAYS = 30
RECENT_EXAM_DAYS = 30
MAX_ITEMS = 10
PRIORITY_ORDER = {'high': 0, 'medium': 1, 'low': 2}


def _section_label(section):
    return section.full_name


def _hhmm(t):
    return t.strftime('%H:%M') if t else None


def default_template(request):
    from timetable.models import TimetableTemplate
    return scope_by_organization(
        TimetableTemplate.objects.filter(is_default=True, is_active=True),
        request, 'academic_year__organization',
    ).order_by('-academic_year__start_date').first()


def teacher_pairs(request, user_profile, employee, template):
    """{(section_id, subject_id): (section, subject)} the teacher teaches."""
    from academics.models import SubjectTeacher
    from timetable.models import TimetableEntry
    pairs = {}
    assignments = scope_by_organization(
        SubjectTeacher.objects.filter(teacher=user_profile, is_active=True, section__is_active=True),
        request, 'section__academic_year__organization',
    ).select_related('section__grade', 'subject')
    for a in assignments:
        pairs[(a.section_id, a.subject_id)] = (a.section, a.subject)
    if employee is not None and template is not None:
        entries = TimetableEntry.objects.filter(
            template=template, teacher=employee, is_active=True, subject__isnull=False,
        ).select_related('section__grade', 'subject')
        for e in entries:
            pairs.setdefault((e.section_id, e.subject_id), (e.section, e.subject))
    return pairs


def todays_schedule(request, employee, template, today):
    """Today's periods for `employee` (own entries + substitutions), ordered by start time."""
    from timetable.models import SubstitutionEntry, TimetableEntry
    if employee is None or template is None:
        return []
    own = list(TimetableEntry.objects.filter(
        template=template, teacher=employee, is_active=True, day_of_week=today.weekday(),
    ).select_related('section__grade', 'subject', 'period'))
    subs_today = SubstitutionEntry.objects.filter(
        date=today, status__in=['approved', 'completed'],
        original_entry__template=template,
    ).select_related('original_entry__section__grade', 'original_entry__subject', 'original_entry__period')
    covered = {s.original_entry_id for s in subs_today if s.substitute_teacher_id != employee.id}
    rows = [(e, False) for e in own if e.id not in covered]
    rows += [(s.original_entry, True) for s in subs_today if s.substitute_teacher_id == employee.id]
    rows.sort(key=lambda r: (r[0].period.start_time, r[0].period.display_order))
    out = []
    for entry, is_sub in rows:
        out.append({
            'entry_id': str(entry.id),
            'period': entry.period.display_order,
            'period_name': entry.period.name,
            'period_id': str(entry.period_id),
            'period_type': entry.period.period_type,
            'start_time': _hhmm(entry.period.start_time),
            'end_time': _hhmm(entry.period.end_time),
            'time_slot': f'{_hhmm(entry.period.start_time)} - {_hhmm(entry.period.end_time)}',
            'subject_id': str(entry.subject_id) if entry.subject_id else None,
            'subject_name': entry.subject.name if entry.subject else entry.period.name,
            'section_id': str(entry.section_id),
            'class_name': _section_label(entry.section),
            'room': entry.room or None,
            'is_substitution': is_sub,
        })
    return out


def _exam_rows(request, pairs, today):
    """
    Applicable exams of the teacher's pairs, one row per (exam, section):
    [{'exam', 'section', 'total', 'entered'}]
    """
    from academics.models import Exam, Student, StudentMark
    if not pairs:
        return []
    subject_ids = {sid for (_sec, sid) in pairs}
    exams = list(scope_by_organization(
        Exam.objects.filter(is_active=True, subject_id__in=subject_ids), request, 'academic_year__organization',
    ).select_related('subject', 'exam_type', 'section', 'grade'))
    matches = []  # (exam, section)
    for ex in exams:
        for (sec_id, sub_id), (section, _subject) in pairs.items():
            if sub_id != ex.subject_id or section.academic_year_id != ex.academic_year_id:
                continue
            if ex.section_id is not None:
                if ex.section_id != sec_id:
                    continue
            elif ex.grade_id != section.grade_id:
                continue
            matches.append((ex, section))
    if not matches:
        return []
    section_ids = {s.id for _e, s in matches}
    strength = {r['current_section_id']: r['n'] for r in scope_by_organization(
        Student.objects.filter(status='active', current_section_id__in=section_ids), request,
    ).values('current_section_id').annotate(n=Count('id'))}
    entered = defaultdict(int)
    marks = scope_by_organization(
        StudentMark.objects.filter(
            exam__in={e.id for e, _s in matches}, student__current_section_id__in=section_ids,
            student__status='active',
        ).filter(Q(marks_obtained__isnull=False) | Q(is_absent=True)),
        request, 'student__organization',
    ).values('exam_id', 'student__current_section_id').annotate(n=Count('id'))
    for r in marks:
        entered[(r['exam_id'], r['student__current_section_id'])] = r['n']
    return [{
        'exam': ex, 'section': sec,
        'total': strength.get(sec.id, 0), 'entered': entered.get((ex.id, sec.id), 0),
    } for ex, sec in matches]


def _exam_item(row):
    ex, sec = row['exam'], row['section']
    evaluated = min(row['entered'], row['total'])
    return {
        'exam_id': str(ex.id),
        'exam_name': ex.name,
        'exam_type': ex.exam_type.name,
        'section_id': str(sec.id),
        'class_name': _section_label(sec),
        'subject_id': str(ex.subject_id),
        'subject_name': ex.subject.name,
        'exam_date': ex.exam_date.isoformat() if ex.exam_date else None,
        'total_students': row['total'],
        'evaluated': evaluated,
        'pending': max(row['total'] - row['entered'], 0),
        'is_published': ex.is_published,
    }


def exam_lists(rows, today):
    """(upcoming_exams, recent_exams)"""
    horizon = today + timedelta(days=UPCOMING_EXAM_DAYS)
    since = today - timedelta(days=RECENT_EXAM_DAYS)
    upcoming = sorted(
        (r for r in rows if r['exam'].exam_date and today <= r['exam'].exam_date <= horizon),
        key=lambda r: (r['exam'].exam_date, r['exam'].name))
    recent = sorted(
        (r for r in rows if r['exam'].exam_date and since <= r['exam'].exam_date < today),
        key=lambda r: r['exam'].exam_date, reverse=True)
    return ([_exam_item(r) for r in upcoming[:MAX_ITEMS]], [_exam_item(r) for r in recent[:MAX_ITEMS]])


def pending_tasks(request, employee, schedule, exam_rows, today):
    """
    Task shape: {task_type: attendance|marks|substitution, description, due_date (ISO),
    priority: high|medium|low, section_id, exam_id, substitution_id}
    """
    from academics.models import Attendance
    from timetable.models import SubstitutionEntry
    tasks = []

    # 1. Attendance not yet marked for sections the teacher has a class with today
    now_time = timezone.localtime().time()
    from academics import attendance_modes
    period_mode = attendance_modes.get_mode(getattr(request, 'organization', None)) == attendance_modes.PERIOD
    first_period = {}
    for item in schedule:
        if item['period_type'] != 'regular' or not item['subject_id']:
            continue
        # period mode: one task per period of the teacher; daily mode: one per section
        first_period.setdefault((item['section_id'], item['period_id']) if period_mode else item['section_id'], item)
    if first_period:
        if period_mode:
            marked = {(str(sec), str(per)) for sec, per in scope_by_organization(
                Attendance.objects.filter(section_id__in={i['section_id'] for i in first_period.values()},
                                          date=today, period__isnull=False),
                request, 'student__organization',
            ).values_list('section_id', 'period_id').distinct()}
        else:
            marked = set(scope_by_organization(
                Attendance.objects.filter(section_id__in=list(first_period), date=today),
                request, 'student__organization',
            ).values_list('section_id', flat=True).distinct())
            marked = {str(m) for m in marked}
        for key, item in first_period.items():
            sec_id = item['section_id']
            if key in marked:
                continue
            started = item['start_time'] <= now_time.strftime('%H:%M')
            tasks.append({
                'task_type': 'attendance',
                'description': f"Mark attendance for {item['class_name']} ({item['subject_name']}, {item['time_slot']})",
                'due_date': today.isoformat(),
                'priority': 'high' if started else 'medium',
                'section_id': sec_id, 'exam_id': None, 'substitution_id': None,
            })

    # 2. Exam marks not fully entered (exam already held, not locked)
    for r in exam_rows:
        ex = r['exam']
        pending = r['total'] - r['entered']
        if ex.is_locked or not ex.exam_date or ex.exam_date > today or r['total'] == 0 or pending <= 0:
            continue
        overdue = (today - ex.exam_date).days
        tasks.append({
            'task_type': 'marks',
            'description': f"Enter marks for {ex.name} - {_section_label(r['section'])}: {pending} of {r['total']} pending",
            'due_date': ex.exam_date.isoformat(),
            'priority': 'high' if overdue > 7 else 'medium',
            'section_id': str(r['section'].id), 'exam_id': str(ex.id), 'substitution_id': None,
        })

    # 3. Substitutions assigned to the teacher that are still pending
    if employee is not None:
        subs = SubstitutionEntry.objects.filter(
            substitute_teacher=employee, status='pending', date__gte=today,
            original_entry__template__academic_year__organization=getattr(request, 'organization', None),
        ).select_related('original_entry__section__grade', 'original_entry__subject', 'original_entry__period')
        for s in subs.order_by('date')[:MAX_ITEMS]:
            e = s.original_entry
            tasks.append({
                'task_type': 'substitution',
                'description': (f"Substitution pending: {_section_label(e.section)} "
                                f"({e.subject.name if e.subject else e.period.name}, {e.period.name}) on {s.date}"),
                'due_date': s.date.isoformat(),
                'priority': 'high' if s.date == today else 'medium',
                'section_id': str(e.section_id), 'exam_id': None, 'substitution_id': str(s.id),
            })

    tasks.sort(key=lambda t: (PRIORITY_ORDER[t['priority']], t['due_date']))
    return tasks


def performance_summary(request, pairs, exam_rows):
    """Average % and pass rate over the latest PUBLISHED exam of each (section, subject) pair."""
    from academics.models import StudentMark
    empty = {
        'exams_considered': 0, 'students_assessed': 0, 'average_percentage': None, 'pass_rate': None,
        'excellent_count': 0, 'good_count': 0, 'average_count': 0, 'needs_improvement_count': 0,
    }
    latest = {}
    for r in exam_rows:
        ex = r['exam']
        if not ex.is_published:
            continue
        key = (r['section'].id, ex.subject_id)
        rank = (ex.exam_date.toordinal() if ex.exam_date else 0, ex.created_at)
        if key not in latest or rank > latest[key][0]:
            latest[key] = (rank, ex, r['section'])
    if not latest:
        return empty
    exams = {ex.id: ex for _r, ex, _s in latest.values()}
    wanted = {(ex.id, sec.id) for _r, ex, sec in latest.values()}
    marks = scope_by_organization(
        StudentMark.objects.filter(
            exam_id__in=list(exams), is_absent=False, marks_obtained__isnull=False, percentage__isnull=False,
            student__current_section_id__in={s for _e, s in wanted}, student__status='active',
        ), request, 'student__organization',
    ).values('exam_id', 'student__current_section_id', 'student_id', 'marks_obtained', 'percentage')
    pcts, passed, buckets = [], 0, [0, 0, 0, 0]
    for m in marks:
        if (m['exam_id'], m['student__current_section_id']) not in wanted:
            continue
        ex = exams[m['exam_id']]
        pct = Decimal(m['percentage'])
        pcts.append(pct)
        if ex.passing_marks is not None:
            passed += m['marks_obtained'] >= ex.passing_marks
        else:
            passed += pct >= PASS_PERCENTAGE
        buckets[0 if pct >= 80 else 1 if pct >= 60 else 2 if pct >= 40 else 3] += 1
    if not pcts:
        return {**empty, 'exams_considered': len(latest)}
    return {
        'exams_considered': len(latest),
        'students_assessed': len(pcts),
        'average_percentage': round(float(sum(pcts) / len(pcts)), 2),
        'pass_rate': round(passed / len(pcts) * 100, 2),
        'excellent_count': buckets[0], 'good_count': buckets[1],
        'average_count': buckets[2], 'needs_improvement_count': buckets[3],
    }


def attendance_by_section(request, section_ids, today):
    """{section_id: % present over the last 30 days or None}"""
    from academics.models import Attendance
    from academics import attendance_modes
    days = attendance_modes.day_records(scope_by_organization(
        Attendance.objects.filter(section_id__in=section_ids, date__gte=today - timedelta(days=30), date__lte=today),
        request, 'student__organization',
    ), getattr(request, 'organization', None))
    total, present = defaultdict(int), defaultdict(int)
    for d in days:
        total[d['section_id']] += 1
        present[d['section_id']] += d['status'] == 'present'
    return {sid: round(present[sid] / n * 100, 1) for sid, n in total.items() if n}
