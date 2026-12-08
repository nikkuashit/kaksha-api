"""
Principal "Today" payload: everything a principal needs on one screen, built
with a fixed handful of queries (no per-row queries) and scoped to ONE school.

Used by DashboardViewSet.principal_today (school admins only).

Sections
* money       fees collected today / this month, outstanding (incl. late fees via
              StudentFee.late_fee_as_of), overdue, % collected of what has fallen
              due so far, and the 5 biggest overdue families.
* attendance  students present/absent/not-yet-marked per section, staff
              present/absent/on leave, timetable periods today with no teacher.
* actions     pending approvals and drafts, each with a count and top items.
* week        exams, fee due dates, holidays and PTMs in the next 7 days and new
              admissions.
* engagement  parents who have signed in at least once, notifications this week.

Definitions that are easy to misread
* "pending"   = everything still owed (amount_due, late fees included), whether
                or not it is due yet. "overdue" is the part past its due date.
* "expected"  = what has fallen due up to today (paid fees' payable amount plus
                unpaid fees due on/before today); percent = paid on that / expected.
* A day is a school day unless it is a Sunday or a Holiday row exists for it; on
  a non-school day attendance chasing and substitution lists are empty.
"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum

from tenants.mixins import require_organization

TOP_N = 5
WEEK_DAYS = 7
ZERO = Decimal('0.00')
UNPAID_EXCLUDED = ('paid', 'waived', 'cancelled')
PRESENT_STAFF = ('checked_in', 'checked_out', 'half_day')


def _money(value):
    return float(Decimal(value or 0).quantize(Decimal('0.01')))


def _name(user):
    if user is None:
        return ''
    return (user.get_full_name() or user.username or '').strip()


def build(request, today):
    org = require_organization(request)
    on_leave_ids = _on_leave_employee_ids(org, today)
    holiday = _holiday_today(org, today)
    school_day = holiday is None and today.weekday() != 6
    unpaid = _unpaid_fees(org, today)
    return {
        'date': today.isoformat(),
        'school_name': org.name,
        'is_school_day': school_day,
        'holiday': holiday,
        'money': _money_section(org, today, unpaid),
        'attendance': _attendance_section(org, today, school_day, on_leave_ids),
        'actions': _actions_section(org),
        'week': _week_section(org, today, unpaid),
        'engagement': _engagement_section(org, today),
        'chronic_absence': _chronic_absence(org, today),
    }


def _chronic_absence(org, today):
    """Students over the school's chronic-absence threshold (report_tools.absence); never breaks Today."""
    try:
        from report_tools.absence import chronic_summary
        return chronic_summary(org, today)
    except Exception:  # noqa: BLE001
        return {'count': 0, 'top': [], 'window_days': 0}


# ---------------------------------------------------------------- shared

def _holiday_today(org, today):
    from hr.models import Holiday
    h = Holiday.all_objects.filter(organization=org, date=today).first()
    return h.name if h else None


def _on_leave_employee_ids(org, today):
    from hr.models import LeaveRequest, StaffAttendance
    approved = set(LeaveRequest.objects.filter(
        employee__organization=org, status='approved',
        start_date__lte=today, end_date__gte=today,
    ).values_list('employee_id', flat=True))
    marked = set(StaffAttendance.objects.filter(
        employee__organization=org, date=today, status='on_leave',
    ).values_list('employee_id', flat=True))
    return approved | marked


def _unpaid_fees(org, today):
    """[(fee, amount_due)] for every unpaid fee of the school (1 query)."""
    from fees.models import StudentFee
    rows = []
    qs = (StudentFee.objects.filter(student__organization=org)
          .exclude(status__in=UNPAID_EXCLUDED)
          .select_related('student', 'fee_structure'))
    for fee in qs:
        total = fee.final_amount + fee.late_fee_as_of(today)
        rows.append((fee, max(ZERO, total - fee.paid_amount), total))
    return rows


# ----------------------------------------------------------------- money

def _money_section(org, today, unpaid):
    from academics.models import StudentParent
    from fees.models import FeePayment, StudentFee

    month_start = today.replace(day=1)
    pay = FeePayment.objects.filter(student_fee__student__organization=org).aggregate(
        today=Sum('amount', filter=Q(payment_date=today)),
        month=Sum('amount', filter=Q(payment_date__gte=month_start, payment_date__lte=today)),
    )
    settled = StudentFee.objects.filter(student__organization=org, status='paid').aggregate(
        payable=Sum('final_amount'), late=Sum('late_fee_charged'), paid=Sum('paid_amount'),
    )

    pending = sum((due for _f, due, _t in unpaid), ZERO)
    overdue_rows = [(f, due) for f, due, _t in unpaid if f.due_date < today and due > 0]
    overdue = sum((due for _f, due in overdue_rows), ZERO)

    expected = (settled['payable'] or ZERO) + (settled['late'] or ZERO)
    collected_on_expected = settled['paid'] or ZERO
    for f, _due, total in unpaid:
        if f.due_date <= today:
            expected += total
            collected_on_expected += f.paid_amount
    percent = None
    if expected > 0:
        percent = round(float(min(collected_on_expected, expected) / expected * 100), 1)

    # Biggest overdue families: siblings share a parent, so group by primary parent.
    per_student = defaultdict(lambda: {'amount': ZERO, 'days': 0, 'fees': 0, 'student': None})
    for f, due in overdue_rows:
        s = per_student[f.student_id]
        s['amount'] += due
        s['fees'] += 1
        s['days'] = max(s['days'], (today - f.due_date).days)
        s['student'] = f.student
    parent_of = {}
    if per_student:
        links = (StudentParent.objects
                 .filter(student__organization=org, student_id__in=_overdue_student_ids(org, today))
                 .select_related('parent').order_by('is_primary'))
        for link in links:  # primary last so it wins
            parent_of[link.student_id] = link.parent
    families = {}
    for sid, s in per_student.items():
        parent = parent_of.get(sid)
        key = ('p', parent.pk) if parent else ('s', sid)
        fam = families.setdefault(key, {
            'family': (f'{parent.first_name} {parent.last_name}'.strip() if parent else s['student'].full_name),
            'phone': (parent.phone if parent else '') or '',
            'students': [], 'amount_due': ZERO, 'days_overdue': 0, 'fee_count': 0,
        })
        fam['students'].append(s['student'].full_name)
        fam['amount_due'] += s['amount']
        fam['fee_count'] += s['fees']
        fam['days_overdue'] = max(fam['days_overdue'], s['days'])
    top = sorted(families.values(), key=lambda x: x['amount_due'], reverse=True)[:TOP_N]
    for fam in top:
        fam['amount_due'] = _money(fam['amount_due'])

    return {
        'collected_today': _money(pay['today']),
        'collected_month': _money(pay['month']),
        'pending_amount': _money(pending),
        'overdue_amount': _money(overdue),
        'overdue_fee_count': len(overdue_rows),
        'overdue_family_count': len(families),
        'expected_amount': _money(expected),
        'collected_percent': percent,
        'top_overdue': top,
    }


def _overdue_student_ids(org, today):
    from fees.models import StudentFee
    return (StudentFee.objects.filter(student__organization=org, due_date__lt=today)
            .exclude(status__in=UNPAID_EXCLUDED).values('student_id'))


# ------------------------------------------------------------ attendance

def _attendance_section(org, today, school_day, on_leave_ids):
    return {
        'students': _students_attendance(org, today, school_day),
        'staff': _staff_attendance(org, today, on_leave_ids),
        'no_teacher': _no_teacher(org, today, school_day, on_leave_ids),
    }


def _students_attendance(org, today, school_day):
    from academics.models import Attendance, Section

    sections = Section.objects.filter(academic_year__organization=org, is_active=True)
    if sections.filter(academic_year__is_current=True).exists():
        sections = sections.filter(academic_year__is_current=True)
    sections = list(sections.select_related('grade', 'class_teacher__user').annotate(
        strength=Count('students', filter=Q(students__status='active')),
    ).order_by('grade__number', 'name'))

    from academics import attendance_modes as am
    mode = am.get_mode(org)
    today_qs = Attendance.objects.filter(date=today, section__academic_year__organization=org)
    # one derived status per student (a daily record, or the day's periods rolled up)
    counts = defaultdict(lambda: defaultdict(int))
    for r in am.day_records(today_qs, org):
        counts[r['section_id']][r['status']] += 1

    missing = {}
    if mode == am.PERIOD:
        scheduled = am.scheduled_period_ids_by_section(org, today, [sec.id for sec in sections])
        marked_periods = defaultdict(set)
        for sec_id, per_id in today_qs.filter(period__isnull=False).values_list('section_id', 'period_id').distinct():
            marked_periods[sec_id].add(per_id)
        missing = {sec.id: len(scheduled.get(sec.id, set()) - marked_periods.get(sec.id, set())) for sec in sections}

    rows, totals = [], defaultdict(int)
    for sec in sections:
        c = counts.get(sec.id, {})
        marked = sum(c.values())
        present = c.get('present', 0) + c.get('late', 0)
        absent = c.get('absent', 0)
        not_marked = max(0, sec.strength - marked)
        row = {
            'section_id': str(sec.id),
            'section': sec.full_name,
            'class_teacher': _name(sec.class_teacher.user) if sec.class_teacher else '',
            'enrolled': sec.strength,
            'present': present,
            'absent': absent,
            'excused': c.get('excused', 0),
            'not_marked': not_marked,
            'marked': marked > 0,
        }
        if mode == am.PERIOD:
            row['partial'] = c.get('partial', 0)
            row['missing_periods'] = missing.get(sec.id, 0)
            row['marked'] = marked > 0 and row['missing_periods'] == 0
        rows.append(row)
        totals['enrolled'] += sec.strength
        totals['present'] += present
        totals['absent'] += absent
        totals['not_marked'] += not_marked
    if not school_day:
        unmarked = []
    elif mode == am.PERIOD:
        # period mode: not marked while any of today's timetable periods for the section has no marks yet
        unmarked = [r for r in rows if r['missing_periods'] > 0 and r['enrolled'] > 0]
    else:
        unmarked = [r for r in rows if not r['marked'] and r['enrolled'] > 0]
    return {
        'mode': mode,
        'enrolled': totals['enrolled'],
        'present': totals['present'],
        'absent': totals['absent'],
        'not_marked': totals['not_marked'],
        'sections_total': len(rows),
        'sections_not_marked': unmarked,
        'by_section': rows,
    }


def _staff_attendance(org, today, on_leave_ids):
    from hr.models import EmployeeProfile, StaffAttendance

    active = set(EmployeeProfile.objects.filter(
        organization=org, employment_status__in=('active', 'on_leave'),
    ).values_list('id', flat=True))
    status_of = dict(StaffAttendance.objects.filter(
        employee__organization=org, date=today,
    ).values_list('employee_id', 'status'))
    present = absent = 0
    for emp in active:
        if emp in on_leave_ids:
            continue
        st = status_of.get(emp)
        if st in PRESENT_STAFF:
            present += 1
        elif st == 'absent':
            absent += 1
    on_leave = len(active & on_leave_ids)
    return {
        'total': len(active),
        'present': present,
        'absent': absent,
        'on_leave': on_leave,
        'not_checked_in': len(active) - present - absent - on_leave,
    }


def _no_teacher(org, today, school_day, on_leave_ids):
    """Regular periods today whose teacher is missing/on leave and not yet covered."""
    from timetable.models import SubstitutionEntry, TimetableEntry
    from . import teacher_dashboard as td

    empty = {'count': 0, 'items': [], 'timetable_set_up': True}
    if not school_day:
        return empty
    template = td.default_template(_Req(org))
    if template is None:
        return {**empty, 'timetable_set_up': False}
    entries = list(TimetableEntry.objects.filter(
        template=template, day_of_week=today.weekday(), is_active=True,
        period__period_type='regular', subject__isnull=False,
    ).select_related('section__grade', 'period', 'subject', 'teacher__user'))
    gaps = [e for e in entries if e.teacher_id is None or e.teacher_id in on_leave_ids]
    if not gaps:
        return empty
    subs = {}
    for s in SubstitutionEntry.objects.filter(
            date=today, original_entry_id__in=[e.id for e in gaps],
    ).exclude(status='cancelled'):
        subs[s.original_entry_id] = s.status
    items = []
    for e in sorted(gaps, key=lambda e: (e.period.start_time, e.period.display_order)):
        sub_status = subs.get(e.id)
        if sub_status in ('approved', 'completed'):
            continue
        items.append({
            'entry_id': str(e.id),
            'section': e.section.full_name,
            'period': e.period.name,
            'start_time': e.period.start_time.strftime('%H:%M'),
            'subject': e.subject.name,
            'teacher': _name(e.teacher.user) if e.teacher else '',
            'reason': 'on_leave' if e.teacher_id else 'no_teacher_assigned',
            'substitution_status': sub_status,  # None = nobody arranged yet; 'pending' = awaiting approval
        })
    return {'count': len(items), 'items': items[:10], 'timetable_set_up': True}


class _Req:
    """Minimal request stand-in so teacher_dashboard helpers can scope by school."""
    def __init__(self, org):
        self.organization = org
        self.user = None


# --------------------------------------------------------------- actions

def _actions_section(org):
    from communications.models import Announcement
    from hr.models import LeaveRequest
    from id_cards.models import IDCard
    from student_certificates.models import CertificateRequest
    from workflows.models import Request

    out = []

    leaves = LeaveRequest.objects.filter(
        employee__organization=org, status__in=('pending', 'partially_approved'))
    top = list(leaves.select_related('employee__user', 'leave_type').order_by('start_date')[:TOP_N])
    out.append(_action(
        'leave_approvals', 'Leave approvals', leaves.count(), '/admin/leave-approvals',
        [{'id': str(r.id), 'title': _name(r.employee.user),
          'subtitle': f'{r.leave_type.name}, {r.total_days:g} day(s)',
          'date': r.start_date.isoformat()} for r in top]))

    pending_wf = ('submitted', 'pending_approval', 'pending_clearance')
    wf = Request.all_objects.filter(organization=org, status__in=pending_wf)
    agg = wf.aggregate(total=Count('id'), tc=Count('id', filter=Q(request_type__slug='transfer-certificate')))
    top = list(wf.select_related('request_type').order_by('submitted_at')[:TOP_N])
    out.append(_action(
        'workflow_approvals', 'Requests awaiting approval', agg['total'], '/admin/requests',
        [{'id': str(r.id), 'title': r.title,
          'subtitle': r.request_type.name,
          'date': r.submitted_at.date().isoformat() if r.submitted_at else None} for r in top],
        extra={'transfer_certificates': agg['tc']}))

    certs = CertificateRequest.objects.filter(student__organization=org, status='pending')
    top = list(certs.select_related('student', 'template').order_by('requested_at')[:TOP_N])
    out.append(_action(
        'certificate_requests', 'Certificate requests', certs.count(), '/admin/certificates/requests',
        [{'id': str(c.id), 'title': c.student.full_name, 'subtitle': c.template.name,
          'date': c.requested_at.date().isoformat()} for c in top]))

    ready = IDCard.all_objects.filter(organization=org, status='ready_to_print').count()
    out.append(_action('id_cards_ready', 'ID cards ready to print', ready, '/admin/id-cards', []))

    drafts = Announcement.all_objects.filter(organization=org, is_published=False)
    top = list(drafts.order_by('-created_at')[:TOP_N])
    out.append(_action(
        'announcement_drafts', 'Announcements in draft', drafts.count(), '/admin/communications/announcements',
        [{'id': str(a.id), 'title': a.title, 'subtitle': a.get_announcement_type_display(),
          'date': a.created_at.date().isoformat()} for a in top]))
    return out


def _action(key, label, count, link, items, extra=None):
    d = {'key': key, 'label': label, 'count': count, 'link': link, 'items': items}
    if extra:
        d.update(extra)
    return d


# ------------------------------------------------------------------ week

def _week_section(org, today, unpaid):
    from academics.models import Exam, Student
    from communications.models import PTMEvent
    from hr.models import Holiday

    end = today + timedelta(days=WEEK_DAYS)
    exams = (Exam.objects.filter(academic_year__organization=org, is_active=True,
                                 exam_date__gte=today, exam_date__lte=end)
             .select_related('subject', 'grade', 'section__grade').order_by('exam_date')[:8])
    exam_rows = [{
        'id': str(e.id), 'name': e.name, 'date': e.exam_date.isoformat(),
        'class_name': e.section.full_name if e.section else e.grade.name,
        'subject': e.subject.name,
    } for e in exams]

    due = defaultdict(lambda: {'count': 0, 'amount': ZERO})
    for f, amount_due, _t in unpaid:
        if today <= f.due_date <= end:
            d = due[f.due_date]
            d['count'] += 1
            d['amount'] += amount_due
    fee_due = [{'date': k.isoformat(), 'count': v['count'], 'amount': _money(v['amount'])}
               for k, v in sorted(due.items())]

    events = []
    for h in Holiday.all_objects.filter(organization=org, date__gte=today, date__lte=end).order_by('date'):
        events.append({'id': str(h.id), 'type': 'holiday', 'title': h.name, 'date': h.date.isoformat()})
    for p in PTMEvent.all_objects.filter(organization=org, date__gte=today, date__lte=end).order_by('date'):
        events.append({'id': str(p.id), 'type': 'ptm', 'title': p.name, 'date': p.date.isoformat()})
    events.sort(key=lambda e: e['date'])

    since = today - timedelta(days=WEEK_DAYS - 1)
    admissions = Student.objects.filter(organization=org).aggregate(
        week=Count('id', filter=Q(admission_date__gte=since, admission_date__lte=today)),
    )['week']
    return {
        'exams': exam_rows,
        'fee_due_dates': fee_due,
        'events': events,
        'new_admissions': admissions,
    }


# ------------------------------------------------------------ engagement

def _engagement_section(org, today):
    from academics.models import Parent
    from django.utils import timezone
    from notifications.models import Notification

    p = Parent.all_objects.filter(organization=org, is_active=True).aggregate(
        total=Count('id'),
        signed_in=Count('id', filter=Q(user_profile__user__last_login__isnull=False)),
    )
    sent = Notification.objects.filter(
        user__profile__organization=org,
        created_at__gte=timezone.now() - timedelta(days=WEEK_DAYS),
    ).count()
    total = p['total']
    return {
        'parents_total': total,
        'parents_signed_in': p['signed_in'],
        'parents_never_signed_in': total - p['signed_in'],
        'signed_in_percent': round(p['signed_in'] / total * 100, 1) if total else None,
        'notifications_this_week': sent,
    }
