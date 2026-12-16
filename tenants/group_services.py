"""
School-group (chain) services: access checks, the roll-up dashboard, billing roll-up,
cross-school report rows and the "copy config from a sibling" cloner.
See tenants/GROUPS.md. Nothing here ever reads another group's data: every query is
restricted to the organization ids of ONE group the caller has an active membership in
(or any group for a super_admin).
"""
import hashlib
from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.db import models, transaction
from django.db.models import Count, F, Q, Sum

from .models import GroupMembership, Organization, SchoolGroup

ZERO = Decimal('0.00')
DASHBOARD_CACHE_SECONDS = 300
UNPAID_EXCLUDED = ('waived', 'cancelled')

CLONE_ITEMS = (
    'fee_structures', 'fee_heads', 'grading', 'holidays', 'leave_policies',
    'settings', 'receipt_template', 'exam_types',
)


# ------------------------------------------------------------------ access

def memberships_for(user):
    return (GroupMembership.objects.filter(user=user, is_active=True, group__is_active=True)
            .select_related('group'))


def membership_for(user, group):
    return memberships_for(user).filter(group=group).first()


def group_orgs(group, active_only=True):
    qs = Organization.objects.filter(group=group).select_related('school', 'subscription')
    return qs.filter(is_active=True) if active_only else qs


def school_location(org):
    school = getattr(org, 'school', None)
    parts = [getattr(school, 'city', '') or org.city, getattr(school, 'state', '') or org.state]
    return ', '.join(p for p in parts if p and p != 'To be updated')


def student_counts(org_ids):
    """{organization_id: active student count}, one query for all schools."""
    from academics.models import Student
    rows = (Student.all_objects.filter(organization_id__in=org_ids, status='active', deleted_at__isnull=True)
            .values('organization_id').annotate(n=Count('id')))
    return {r['organization_id']: r['n'] for r in rows}


def school_summary(org, students):
    school = getattr(org, 'school', None)
    sub = getattr(org, 'subscription', None) if hasattr(org, 'subscription') else None
    return {
        'id': str(org.id), 'slug': org.slug, 'name': org.name,
        'short_name': (getattr(school, 'short_name', '') or ''),
        'location': school_location(org), 'is_active': org.is_active,
        'subscription_status': sub.status if sub else None,
        'student_count': students,
    }


def _subscription_status(org):
    try:
        return org.subscription.status
    except Exception:  # noqa: BLE001 - no subscription row
        return None


# ------------------------------------------------------------------ dashboard

def _fees(org_ids):
    """{org_id: (billed, collected)} for fees of each school's current academic year
    (all years for a school that has none flagged current). Late fees are not included."""
    from academics.models import AcademicYear
    from fees.models import StudentFee
    current = set(AcademicYear.all_objects
                  .filter(organization_id__in=org_ids, is_current=True)
                  .values_list('organization_id', flat=True))
    qs = (StudentFee.objects.filter(student__organization_id__in=org_ids)
          .exclude(status__in=UNPAID_EXCLUDED)
          .filter(Q(academic_year__is_current=True) | ~Q(student__organization_id__in=current)))
    rows = qs.values('student__organization_id').annotate(
        billed=Sum('final_amount'), collected=Sum('paid_amount'))
    return {r['student__organization_id']: (r['billed'] or ZERO, r['collected'] or ZERO) for r in rows}


def _staff_counts(org_ids):
    from hr.models import EmployeeProfile
    rows = (EmployeeProfile.all_objects.filter(
        organization_id__in=org_ids, employment_status__in=('active', 'on_leave'), deleted_at__isnull=True)
        .values('organization_id').annotate(n=Count('id')))
    return {r['organization_id']: r['n'] for r in rows}


def _attendance_today(org, today):
    """(marked, present, sections_not_marked) from the principal-today helpers."""
    from reports import principal_today as pt
    holiday = pt._holiday_today(org, today)
    school_day = holiday is None and today.weekday() != 6
    data = pt._students_attendance(org, today, school_day)
    marked = present = 0
    for r in data['by_section']:
        marked += r['present'] + r['absent'] + r['excused'] + r.get('partial', 0)
        present += r['present']
    return marked, present, len(data['sections_not_marked'])


def _chronic(org, today):
    try:
        from report_tools.absence import chronic_summary
        return chronic_summary(org, today)['count']
    except Exception:  # noqa: BLE001 - never break the roll-up
        return 0


def _money(v):
    return float(Decimal(v or 0).quantize(Decimal('0.01')))


def _pct(num, den):
    return round(num / den * 100, 1) if den else None


def dashboard_cache_key(group, orgs, today):
    from academics.models import AttendanceSettings
    latest = (AttendanceSettings.all_objects.filter(organization__in=[o.id for o in orgs])
              .aggregate(m=models.Max('updated_at'))['m'])
    ids = ','.join(sorted(str(o.id) for o in orgs))
    # hashlib, not hash(): str hashes differ per process, which made every worker miss the shared cache
    ids_digest = hashlib.sha1(ids.encode()).hexdigest()[:16]
    return f'group-dash:{group.id}:{ids_digest}:{latest.timestamp() if latest else 0}:{today.isoformat()}'


def build_dashboard(group, today=None):
    from django.utils import timezone
    today = today or timezone.localdate()
    orgs = list(group_orgs(group))
    key = dashboard_cache_key(group, orgs, today)
    hit = cache.get(key)
    if hit is not None:
        return hit

    ids = [o.id for o in orgs]
    students = student_counts(ids)
    staff = _staff_counts(ids)
    fees = _fees(ids)
    schools = []
    t = defaultdict(lambda: ZERO)
    t_marked = t_present = 0
    for org in orgs:
        marked, present, not_marked = _attendance_today(org, today)
        billed, collected = fees.get(org.id, (ZERO, ZERO))
        outstanding = billed - collected
        chronic = _chronic(org, today)
        schools.append({
            'slug': org.slug, 'name': org.name,
            'students': students.get(org.id, 0), 'staff': staff.get(org.id, 0),
            'attendance_percent_today': _pct(present, marked),
            'sections_not_marked': not_marked,
            'fees_billed': _money(billed), 'fees_collected': _money(collected),
            'fees_outstanding': _money(outstanding),
            'collection_percent': _pct(collected, billed),
            'chronic_absent_students': chronic,
            'subscription_status': _subscription_status(org),
        })
        t['students'] += students.get(org.id, 0)
        t['staff'] += staff.get(org.id, 0)
        t['billed'] += billed
        t['collected'] += collected
        t['chronic'] += chronic
        t_marked += marked
        t_present += present
    data = {
        'group': {'id': str(group.id), 'name': group.name},
        'generated_at': timezone.now().isoformat(),
        'totals': {
            'schools': len(orgs), 'students': int(t['students']), 'staff': int(t['staff']),
            'fees_billed': _money(t['billed']), 'fees_collected': _money(t['collected']),
            'fees_outstanding': _money(t['billed'] - t['collected']),
            'attendance_percent_today': _pct(t_present, t_marked),
            'chronic_absent_students': int(t['chronic']),
        },
        'schools': schools,
    }
    cache.set(key, data, DASHBOARD_CACHE_SECONDS)
    return data


# ------------------------------------------------------------------ billing

def build_billing(group, period=None):
    from .pricing_engine import calculate_pricing_from_quote, quote_organizations
    orgs = list(group_orgs(group))
    quotes = quote_organizations(orgs, period)
    rows = []
    total = {'student_count': 0, 'subtotal': ZERO, 'gst_amount': ZERO, 'calculated_total': ZERO}
    by_kind = {}
    for org in orgs:
        q = quotes[org.id]
        p = calculate_pricing_from_quote(q)
        rows.append({'slug': org.slug, 'name': org.name,
                     'subscription_status': _subscription_status(org), **p})
        for k in total:
            total[k] += p[k]
        for line in q['lines']:
            by_kind[line['kind']] = by_kind.get(line['kind'], ZERO) + line['amount']
    return {
        'group': {'id': str(group.id), 'name': group.name},
        'schools': rows,
        'total': {**total, 'amount_payable': ZERO, 'billing_enabled': False,
                  'breakdown': {'by_kind': by_kind}},
    }


# ------------------------------------------------------------------ report rows

STUDENT_IDENTITY = ['School', 'Admission no', 'Student', 'Class', 'Status']
STUDENT_OWNER_EXTRA = ['Gender', 'Date of birth', 'Phone', 'Email']


def _class_name(student):
    sec = student.current_section
    return sec.full_name if sec else ''


def report_students(orgs, owner):
    from academics.models import Student
    by_id = {o.id: o for o in orgs}
    qs = (Student.all_objects.filter(organization_id__in=list(by_id), deleted_at__isnull=True)
          .select_related('current_section__grade').order_by('organization__name', 'first_name', 'last_name'))
    headers = STUDENT_IDENTITY + (STUDENT_OWNER_EXTRA if owner else [])
    rows = []
    for s in qs:
        row = [by_id[s.organization_id].name, s.admission_number, s.full_name, _class_name(s), s.status]
        if owner:
            row += [s.gender, s.date_of_birth.isoformat() if s.date_of_birth else '', s.phone, s.email]
        rows.append(row)
    return 'Group students', headers, rows


def report_fees(orgs):
    from fees.models import StudentFee
    by_id = {o.id: o for o in orgs}
    qs = (StudentFee.objects.filter(student__organization_id__in=list(by_id), student__deleted_at__isnull=True)
          .select_related('student__current_section__grade', 'fee_structure__fee_type')
          .order_by('student__organization__name', 'student__first_name', 'due_date'))
    headers = STUDENT_IDENTITY + ['Fee', 'Due date', 'Billed', 'Paid', 'Balance', 'Fee status']
    rows = []
    for f in qs:
        s = f.student
        ft = f.fee_structure.fee_type
        rows.append([by_id[s.organization_id].name, s.admission_number, s.full_name, _class_name(s), s.status,
                     ft.name if ft else '', f.due_date.isoformat(), f.final_amount, f.paid_amount,
                     f.final_amount - f.paid_amount, f.status])
    return 'Group fees', headers, rows


def report_attendance(orgs, today=None):
    """Per school: today's attendance numbers plus chronic-absence count (one row per school)."""
    from django.utils import timezone
    today = today or timezone.localdate()
    counts = student_counts([o.id for o in orgs])
    headers = ['School', 'Date', 'Students', 'Marked', 'Present', 'Attendance %', 'Sections not marked',
               'Chronic absentees']
    rows = []
    for org in sorted(orgs, key=lambda o: o.name):
        marked, present, not_marked = _attendance_today(org, today)
        rows.append([org.name, today.isoformat(), counts.get(org.id, 0), marked, present,
                     _pct(present, marked), not_marked, _chronic(org, today)])
    return 'Group attendance', headers, rows


# ------------------------------------------------------------------ cloning (config only)

_SKIP_TYPES = (models.FileField, models.ForeignKey, models.OneToOneField, models.ManyToManyField)


def _cfg(obj, exclude=()):
    """Plain field values to copy: never pk, school, timestamps, files, relations."""
    out = {}
    for f in obj._meta.concrete_fields:
        if f.primary_key or f.name in ('organization', 'created_at', 'updated_at', 'deleted_at', *exclude):
            continue
        if isinstance(f, _SKIP_TYPES) or getattr(f, 'auto_now', False) or getattr(f, 'auto_now_add', False):
            continue
        out[f.name] = getattr(obj, f.name)
    return out


class CloneError(Exception):
    pass


def clone_config(source, target, items):
    """Copy ONLY configuration from `source` to `target` (both Organizations) via the models'
    normal create path. Never copies people, students, fees owed, marks, attendance or files.
    Caller wraps this in a transaction. Returns {item: rows_created}."""
    from academics.models import (
        AcademicYear, AttendanceSettings, ExamType, Grade, GradeType, GradeRange, GradingScale,
        GradingSystem, SchoolSettings,
    )
    from fees.models import FeeStructure, FeeType
    from fees.models_heads import FeeHead, ReceiptTemplate
    from hr.models import Holiday, LeavePolicy, LeaveType

    unknown = [i for i in items if i not in CLONE_ITEMS]
    if unknown:
        raise CloneError(f'Unknown clone item(s): {", ".join(sorted(unknown))}')
    done = {}

    if 'fee_heads' in items:
        n = 0
        for h in FeeHead.all_objects.filter(organization=source):
            if not FeeHead.all_objects.filter(organization=target, code=h.code).exists():
                FeeHead.all_objects.create(organization=target, **_cfg(h))
                n += 1
        done['fee_heads'] = n

    if 'fee_structures' in items:
        n = 0
        src_year = AcademicYear.all_objects.filter(organization=source, is_current=True).first()
        dst_year = AcademicYear.all_objects.filter(organization=target, is_current=True).first()
        if src_year is not None and dst_year is not None:
            for fs in (FeeStructure.objects.filter(academic_year=src_year)
                       .select_related('fee_type', 'fee_head', 'grade')):
                ft = FeeType.all_objects.filter(organization=target, code=fs.fee_type.code).first()
                if ft is None:
                    ft = FeeType.all_objects.create(organization=target, **_cfg(fs.fee_type))
                grade = Grade.objects.filter(academic_year=dst_year, number=fs.grade.number).first()
                if grade is None:  # level skeleton only (no sections, no subjects)
                    gt_src = fs.grade.grade_type
                    gt = GradeType.all_objects.filter(organization=target, number=fs.grade.number).first()
                    if gt is None:
                        gt = GradeType.all_objects.create(
                            organization=target, **(_cfg(gt_src) if gt_src else
                                                    {'number': fs.grade.number, 'name': fs.grade.name}))
                    grade = Grade.objects.create(grade_type=gt, academic_year=dst_year,
                                                 number=fs.grade.number, name=fs.grade.name)
                if FeeStructure.objects.filter(academic_year=dst_year, grade=grade, fee_type=ft).exists():
                    continue
                head = None
                if fs.fee_head_id:
                    head = FeeHead.all_objects.filter(organization=target, code=fs.fee_head.code).first()
                FeeStructure.objects.create(
                    academic_year=dst_year, grade=grade, fee_type=ft, fee_head=head, **_cfg(fs))
                n += 1
        done['fee_structures'] = n

    if 'grading' in items:
        n = 0
        for scale in GradingScale.all_objects.filter(organization=source):
            if GradingScale.all_objects.filter(organization=target, name=scale.name).exists():
                continue
            new = GradingScale.all_objects.create(organization=target, **_cfg(scale))
            for r in scale.ranges.all():
                GradeRange.objects.create(grading_scale=new, **_cfg(r))
            n += 1
        for gs in GradingSystem.all_objects.filter(organization=source):
            if not GradingSystem.all_objects.filter(
                    organization=target, name=gs.name, grade_name=gs.grade_name).exists():
                GradingSystem.all_objects.create(organization=target, **_cfg(gs))
                n += 1
        done['grading'] = n

    if 'holidays' in items:
        n = 0
        for h in Holiday.all_objects.filter(organization=source):
            if not Holiday.all_objects.filter(organization=target, name=h.name, date=h.date).exists():
                Holiday.all_objects.create(organization=target, **_cfg(h, exclude=('year',)))
                n += 1
        done['holidays'] = n

    if 'leave_policies' in items:
        n = 0
        for lt in LeaveType.all_objects.filter(organization=source):
            new_lt = (LeaveType.all_objects.filter(organization=target, code=lt.code).first()
                      or LeaveType.all_objects.create(organization=target, **_cfg(lt)))
            for pol in lt.policies.all():
                if not LeavePolicy.objects.filter(leave_type=new_lt, name=pol.name).exists():
                    # designations are staff-structure, not config: not copied
                    LeavePolicy.objects.create(leave_type=new_lt, **_cfg(pol))
                    n += 1
        done['leave_policies'] = n

    if 'settings' in items:
        n = 0
        src = SchoolSettings.all_objects.filter(organization=source).first()
        dst = SchoolSettings.all_objects.filter(organization=target).first()
        if src is not None and dst is not None:
            for f in ('roll_number_sort_by', 'report_card_board', 'report_card_language', 'admission_number_prefix'):
                if hasattr(src, f):
                    setattr(dst, f, getattr(src, f))
            dst.save()
            n += 1
        a_src = AttendanceSettings.all_objects.filter(organization=source).first()
        if a_src is not None:
            values = _cfg(a_src, exclude=('mode_changed_at',))
            a_dst, created = AttendanceSettings.all_objects.get_or_create(organization=target, defaults=values)
            if not created:
                for k, v in values.items():
                    setattr(a_dst, k, v)
                a_dst.save()
            n += 1
        done['settings'] = n

    if 'receipt_template' in items:
        n = 0
        src = ReceiptTemplate.all_objects.filter(organization=source).first()
        if src is not None and not ReceiptTemplate.all_objects.filter(organization=target).exists():
            ReceiptTemplate.all_objects.create(organization=target, **_cfg(src))
            n = 1
        done['receipt_template'] = n

    if 'exam_types' in items:
        n = 0
        for et in ExamType.all_objects.filter(organization=source):
            if not ExamType.all_objects.filter(organization=target, code=et.code).exists():
                ExamType.all_objects.create(organization=target, **_cfg(et))
                n += 1
        done['exam_types'] = n
    return done
