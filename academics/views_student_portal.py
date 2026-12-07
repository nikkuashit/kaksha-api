"""Student portal: the signed-in student's own home, grades, assignments and achievements.

Every endpoint works on the signed-in student's own record only (role must be
'student'), inside their own school, and is read-only except for submitting
the student's own homework. Nothing here is invented: empty means empty.
Students never see fee information on these endpoints.
"""
import calendar
import os
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone
from rest_framework import status as http
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from communications.attachments import ATTACHMENT_EXTENSIONS, max_file_mb
from communications.models import Announcement, Circular
from timetable.models import TimetableEntry, TimetableTemplate
from visitors.validators import validate_upload

from . import attendance_modes
from .models import (
    Attendance, Exam, Student, ExamResult, Homework, HomeworkSubmission, StudentMark,
)

MAX_TEXT = 5000
PERFECT_MONTH_MIN_DAYS = 10
TERM_MIN_DAYS = 10
TERM_THRESHOLD = 95
STREAK_MIN = 5
SCORE_THRESHOLD = 90
MAX_SCORE_BADGES = 10


# ---------------------------------------------------------------- helpers
def _num(value, places=2):
    if value is None:
        return None
    return round(float(value), places)


def _pct(obtained, maximum):
    if obtained is None or not maximum:
        return None
    return round(float(Decimal(obtained) / Decimal(maximum) * 100), 2)


def _name(profile):
    if profile is None:
        return ''
    return profile.user.get_full_name() or profile.user.username


def _paging(request, default=20, cap=50):
    def _int(key, fallback):
        try:
            return max(1, int(request.query_params.get(key, fallback)))
        except (TypeError, ValueError):
            return fallback
    return _int('page', 1), min(_int('page_size', default), cap)


def _file_url(request, field):
    if not field:
        return None
    from kaksha.private_files import sign_file_url
    return sign_file_url(request, field)


class StudentPortalBase(APIView):
    permission_classes = [IsAuthenticated]

    def own_student(self, request):
        profile = getattr(request.user, 'profile', None)
        if profile is None or profile.role != 'student':
            raise PermissionDenied('Only students can use this endpoint.')
        student = (Student.all_objects
                   .select_related('current_section__grade', 'current_section__academic_year')
                   .filter(user_profile=profile, deleted_at__isnull=True).first())
        if student is None:
            raise NotFound('No student record is linked to this account.')
        if student.organization_id != profile.organization_id:
            raise PermissionDenied('This record belongs to another school.')
        return student

    @staticmethod
    def section_of(student):
        """The student's current section, only if it belongs to the student's own school."""
        section = student.current_section
        if section is not None and section.academic_year.organization_id != student.organization_id:
            return None
        return section


def _published_marks(student):
    """The student's submitted marks in published, active exams. The only marks a student may see."""
    return (StudentMark.objects
            .filter(student=student, status='submitted', exam__is_published=True, exam__is_active=True,
                    exam__academic_year__organization_id=student.organization_id)
            .select_related('exam', 'exam__subject', 'exam__exam_type', 'exam__academic_year'))


def _mark_row(m):
    pct = None if m.is_absent else _pct(m.marks_obtained, m.exam.max_marks)
    return {
        'exam_id': str(m.exam_id),
        'exam_name': m.exam.name,
        'exam_type': m.exam.exam_type.name,
        'subject': m.exam.subject.name,
        'subject_code': m.exam.subject.code,
        'exam_date': m.exam.exam_date,
        'marks_obtained': None if m.is_absent else _num(m.marks_obtained),
        'max_marks': _num(m.exam.max_marks),
        'percentage': pct,
        'grade': '' if m.is_absent else m.grade,
        'is_absent': m.is_absent,
        'passing_marks': _num(m.exam.passing_marks),
        'passed': (None if pct is None or m.exam.passing_marks is None
                   else m.marks_obtained >= m.exam.passing_marks),
        'remarks': m.remarks,
    }


def _published_results(student):
    return (ExamResult.objects
            .filter(student=student, is_published=True, academic_year__organization_id=student.organization_id)
            .select_related('exam_type', 'academic_year'))


def _attendance_summary(records):
    counts = {'present': 0, 'absent': 0, 'late': 0, 'excused': 0, 'partial': 0}
    for r in records:
        if r.status in counts:
            counts[r.status] += 1
    total = sum(counts.values())
    attended = counts['present'] + counts['late']
    return {
        **counts,
        'total_days': total,
        'percentage': round(attended / total * 100, 1) if total else None,
    }


def _homework_for(student, section):
    if section is None:
        return Homework.objects.none()
    return Homework.objects.filter(
        section=section, is_active=True, section__academic_year__organization_id=student.organization_id,
    ).select_related('subject', 'teacher__user')


def _hw_status(sub):
    if sub is None:
        return 'pending'
    if sub.marks_obtained is not None or sub.graded_at is not None:
        return 'graded'
    if sub.status == 'late_submission' or (sub.status == 'submitted' and sub.is_late):
        return 'late'
    if sub.status == 'submitted':
        return 'submitted'
    return 'pending'


def _subs_for(student, hws):
    """The student's own submissions keyed by homework id (homework attached to avoid extra queries)."""
    by_id = {h.id: h for h in hws}
    subs = {}
    for sub in HomeworkSubmission.objects.filter(student=student, homework_id__in=list(by_id)):
        sub.homework = by_id[sub.homework_id]
        subs[sub.homework_id] = sub
    return subs


def _on_time(sub):
    return (sub is not None and sub.status in ('submitted',) and not sub.is_late) or \
           (sub is not None and sub.status == 'submitted' and sub.submitted_at is None)


def _submission_payload(request, sub):
    if sub is None:
        return None
    return {
        'id': str(sub.id),
        'status': sub.status,
        'submitted_at': sub.submitted_at,
        'is_late': sub.status == 'late_submission' or sub.is_late,
        'text': sub.submission_text,
        'file_name': os.path.basename(sub.submission_file.name) if sub.submission_file else None,
        'file_url': _file_url(request, sub.submission_file),
    }


def _assignment_payload(request, hw, sub, today):
    st = _hw_status(sub)
    graded = st == 'graded'
    return {
        'id': str(hw.id),
        'title': hw.title,
        'description': hw.description,
        'subject': hw.subject.name,
        'teacher': _name(hw.teacher),
        'priority': hw.priority,
        'assigned_date': hw.assigned_date,
        'due_date': hw.due_date,
        'days_until_due': (hw.due_date - today).days,
        'is_overdue': st == 'pending' and hw.due_date < today,
        'status': st,
        'attachment_url': _file_url(request, hw.attachment),
        'submission': _submission_payload(request, sub),
        'grade': ({
            'marks_obtained': _num(sub.marks_obtained),
            'max_marks': _num(sub.max_marks),
            'percentage': _pct(sub.marks_obtained, sub.max_marks),
            'feedback': sub.teacher_feedback,
            'graded_at': sub.graded_at,
        } if graded else None),
        'can_submit': st == 'pending',
    }


def _audience_items(student, section, today, now, limit):
    org = student.organization_id
    grade = section.grade if section is not None else None
    audience = Q(target_audience__in=['all', 'students'])
    if grade is not None:
        audience |= Q(target_audience='specific_grades', target_grades=grade)
    ann = (Announcement.all_objects
           .filter(organization_id=org, is_published=True, publish_date__lte=now)
           .filter(Q(expiry_date__isnull=True) | Q(expiry_date__gte=now))
           .filter(audience).distinct().order_by('-publish_date')[:limit])
    circ = (Circular.all_objects
            .filter(organization_id=org, is_published=True, publish_date__lte=now,
                    target_audience__in=['all', 'students'])
            .filter(Q(expiry_date__isnull=True) | Q(expiry_date__gte=today))
            .distinct().order_by('-publish_date')[:limit])
    items = [{
        'id': str(a.id), 'kind': 'announcement', 'title': a.title, 'summary': a.content[:200],
        'category': a.announcement_type, 'priority': a.priority, 'date': a.publish_date,
    } for a in ann] + [{
        'id': str(c.id), 'kind': 'circular', 'title': c.title, 'summary': (c.description or c.content)[:200],
        'category': c.category, 'priority': 'medium', 'date': c.publish_date,
    } for c in circ]
    items.sort(key=lambda i: i['date'], reverse=True)
    return items[:limit]


def _student_card(student, section):
    return {
        'id': str(student.id),
        'name': f'{student.first_name} {student.last_name}'.strip(),
        'grade_name': section.grade.name if section else '',
        'section_name': section.full_name if section else '',
        'section_letter': section.name if section else '',
        'roll_number': student.roll_number,
    }


# ------------------------------------------------------------------- home
class StudentPortalHomeView(StudentPortalBase):
    def get(self, request):
        student = self.own_student(request)
        section = self.section_of(student)
        today = timezone.localdate()
        now = timezone.now()

        # today's timetable
        periods = []
        if section is not None:
            template = TimetableTemplate.objects.filter(
                academic_year=section.academic_year, is_default=True, is_active=True,
                academic_year__organization_id=student.organization_id,
            ).first()
            if template is not None:
                entries = (TimetableEntry.objects
                           .filter(template=template, section=section, is_active=True, day_of_week=today.weekday())
                           .select_related('period', 'subject', 'teacher__user')
                           .order_by('period__display_order', 'period__start_time'))
                periods = [{
                    'period': e.period.name, 'period_type': e.period.period_type,
                    'start_time': e.period.start_time.strftime('%H:%M'), 'end_time': e.period.end_time.strftime('%H:%M'),
                    'subject': e.subject.name if e.subject else '',
                    'teacher': e.teacher.full_name if e.teacher else '', 'room': e.room,
                } for e in entries]

        # attendance
        month_start = today.replace(day=1)
        recent = attendance_modes.day_objects(
            Attendance.objects.filter(student=student, date__gte=month_start - timedelta(days=45), date__lte=today),
            student.organization, newest_first=True, limit=200)
        this_month = _attendance_summary([r for r in recent if r.date >= month_start])
        last_days, seen = [], set()
        for r in recent:
            if r.date in seen:
                continue
            seen.add(r.date)
            last_days.append({'date': r.date, 'status': r.status})
            if len(last_days) == 5:
                break

        # homework
        pending, next_due, overdue = 0, [], 0
        if section is not None:
            hws = list(_homework_for(student, section))
            subs = _subs_for(student, hws)
            for hw in sorted(hws, key=lambda h: h.due_date):
                if _hw_status(subs.get(hw.id)) != 'pending':
                    continue
                if hw.due_date < today:
                    overdue += 1
                else:
                    pending += 1
                    if len(next_due) < 3:
                        next_due.append({'id': str(hw.id), 'title': hw.title, 'subject': hw.subject.name,
                                         'due_date': hw.due_date, 'days_until_due': (hw.due_date - today).days})

        # latest results
        latest = list(_published_marks(student).filter(is_absent=False)
                      .order_by(F('exam__exam_date').desc(nulls_last=True), '-submitted_at')[:3])

        # next exam
        next_exam = None
        if section is not None:
            ex = (Exam.objects.filter(academic_year=section.academic_year, is_active=True, exam_date__gte=today,
                                      academic_year__organization_id=student.organization_id)
                  .filter(Q(section=section) | Q(section__isnull=True, grade=section.grade))
                  .select_related('subject', 'exam_type').order_by('exam_date').first())
            if ex is not None:
                next_exam = {'id': str(ex.id), 'name': ex.name, 'subject': ex.subject.name,
                             'exam_type': ex.exam_type.name, 'exam_date': ex.exam_date,
                             'days_until': (ex.exam_date - today).days}

        return Response({
            'today': today,
            'weekday': calendar.day_name[today.weekday()],
            'student': _student_card(student, section),
            'timetable_today': periods,
            'attendance': {'month': today.strftime('%B %Y'), 'this_month': this_month, 'last_5_days': last_days,
                           'mode': attendance_modes.get_mode(student.organization)},
            'homework': {'pending_count': pending, 'overdue_count': overdue, 'next_due': next_due},
            'latest_results': [_mark_row(m) for m in latest],
            'announcements': _audience_items(student, section, today, now, 3),
            'next_exam': next_exam,
        })


# ----------------------------------------------------------------- grades
class StudentPortalGradesView(StudentPortalBase):
    def get(self, request):
        student = self.own_student(request)
        page, size = _paging(request, default=10, cap=50)
        marks = list(_published_marks(student).order_by(
            '-exam__academic_year__start_date', 'exam__exam_type__display_order', 'exam__subject__name'))
        results = {(r.exam_type_id, r.academic_year_id): r for r in _published_results(student)}

        groups, order = {}, []
        sub_acc = {}
        all_pcts = []
        for m in marks:
            key = (m.exam.exam_type_id, m.exam.academic_year_id)
            if key not in groups:
                groups[key] = {'exam_type': {'id': str(m.exam.exam_type_id), 'name': m.exam.exam_type.name,
                                             'code': m.exam.exam_type.code},
                               'academic_year': m.exam.academic_year.name, 'subjects': []}
                order.append(key)
            row = _mark_row(m)
            groups[key]['subjects'].append(row)
            if row['percentage'] is not None:
                all_pcts.append(row['percentage'])
                acc = sub_acc.setdefault(row['subject'], [])
                acc.append(row['percentage'])
        for key in order:
            g = groups[key]
            r = results.get(key)
            dates = [s['exam_date'] for s in g['subjects'] if s['exam_date']]
            g['exam_date'] = max(dates) if dates else None
            g['result'] = None if r is None else {
                'total_marks_obtained': _num(r.total_marks_obtained), 'total_max_marks': _num(r.total_max_marks),
                'percentage': _num(r.percentage), 'grade': r.grade, 'rank': r.rank, 'published_at': r.published_at,
            }
        ordered = [groups[k] for k in order]
        start = (page - 1) * size
        return Response({
            'count': len(ordered), 'page': page, 'page_size': size,
            'exams': ordered[start:start + size],
            'subject_averages': sorted(
                [{'subject': s, 'average': round(sum(v) / len(v), 2), 'exams_count': len(v)}
                 for s, v in sub_acc.items()], key=lambda x: x['subject']),
            'overall_average': round(sum(all_pcts) / len(all_pcts), 2) if all_pcts else None,
            'note': 'Only published results are shown. Averages use every published mark that is not an absence.',
        })


# ------------------------------------------------------------ assignments
class StudentPortalAssignmentsView(StudentPortalBase):
    def get(self, request):
        student = self.own_student(request)
        section = self.section_of(student)
        today = timezone.localdate()
        page, size = _paging(request, default=20, cap=50)
        wanted = request.query_params.get('status')

        hws = list(_homework_for(student, section).order_by('-due_date', 'title')[:500])
        subs = _subs_for(student, hws)
        rows = [_assignment_payload(request, h, subs.get(h.id), today) for h in hws]
        counts = {k: 0 for k in ('pending', 'submitted', 'late', 'graded')}
        for r in rows:
            counts[r['status']] += 1
        if wanted in counts:
            rows = [r for r in rows if r['status'] == wanted]
        start = (page - 1) * size
        return Response({
            'count': len(rows), 'page': page, 'page_size': size,
            'summary': {**counts, 'overdue': sum(1 for r in rows if r['is_overdue']), 'total': len(hws)},
            'results': rows[start:start + size],
            'submissions_enabled': True,
            'submission_rules': {
                'max_file_mb': max_file_mb(), 'allowed_extensions': list(ATTACHMENT_EXTENSIONS),
                'max_text_length': MAX_TEXT, 'late_submissions_allowed': True,
                'note': 'One submission per assignment. Work handed in after the due date is marked late.',
            },
        })


class StudentPortalSubmitView(StudentPortalBase):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request, pk):
        student = self.own_student(request)
        section = self.section_of(student)
        try:
            hw = _homework_for(student, section).filter(pk=pk).first()
        except (ValueError, DjangoValidationError):  # malformed uuid
            hw = None
        if hw is None:
            raise NotFound('Assignment not found.')

        text = (request.data.get('submission_text') or request.data.get('text') or '').strip()
        upload = request.FILES.get('file')
        if not text and upload is None:
            raise ValidationError({'detail': 'Add some text or attach a file to submit.'})
        if len(text) > MAX_TEXT:
            raise ValidationError({'submission_text': f'Keep the text under {MAX_TEXT} characters.'})
        if upload is not None:
            try:
                validate_upload(upload, ATTACHMENT_EXTENSIONS, max_file_mb())
            except ValidationError as exc:
                raise ValidationError({'file': f'{upload.name}: {exc.detail[0]}'})

        now = timezone.now()
        late = timezone.localdate() > hw.due_date
        try:
            with transaction.atomic():
                sub, _ = HomeworkSubmission.objects.select_for_update().get_or_create(
                    homework=hw, student=student)
                if sub.status in ('submitted', 'late_submission') or sub.marks_obtained is not None:
                    return Response({'detail': 'You have already submitted this assignment.'},
                                    status=http.HTTP_409_CONFLICT)
                sub.submission_text = text
                if upload is not None:
                    sub.submission_file = upload
                sub.status = 'late_submission' if late else 'submitted'
                sub.submitted_at = now
                sub.save()
        except IntegrityError:
            return Response({'detail': 'You have already submitted this assignment.'},
                            status=http.HTTP_409_CONFLICT)
        return Response(_assignment_payload(request, hw, sub, timezone.localdate()), status=http.HTTP_201_CREATED)


# ----------------------------------------------------------- achievements
HOW_IT_WORKS = [
    {'key': 'perfect_attendance', 'rule': f'Present on every recorded day of a completed month '
                                          f'(at least {PERFECT_MONTH_MIN_DAYS} recorded days).'},
    {'key': 'attendance_95', 'rule': f'Attendance of {TERM_THRESHOLD}% or more this academic year so far '
                                     f'(present or late counts as attended; at least {TERM_MIN_DAYS} recorded days).'},
    {'key': 'score_90', 'rule': f'A mark of {SCORE_THRESHOLD}% or more in a published exam subject.'},
    {'key': 'top_3_rank', 'rule': 'A class rank of 1, 2 or 3 in a published result.'},
    {'key': 'homework_streak', 'rule': f'{STREAK_MIN} or more assignments in a row handed in on time.'},
]


def _month_end(d):
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


class StudentPortalAchievementsView(StudentPortalBase):
    def get(self, request):
        student = self.own_student(request)
        section = self.section_of(student)
        today = timezone.localdate()
        items = []

        # attendance (this academic year to date)
        if section is not None:
            ay = section.academic_year
            start, end = ay.start_date, min(today, ay.end_date)
            recs = attendance_modes.day_objects(
                Attendance.objects.filter(student=student, date__gte=start, date__lte=end),
                student.organization)[:2000]
            by_month = {}
            for r in recs:
                by_month.setdefault((r.date.year, r.date.month), []).append(r)
            for (y, m), rows in sorted(by_month.items()):
                last_day = date(y, m, calendar.monthrange(y, m)[1])
                if last_day >= today or len(rows) < PERFECT_MONTH_MIN_DAYS:
                    continue
                if all(r.status == 'present' for r in rows):
                    label = date(y, m, 1).strftime('%B %Y')
                    items.append({
                        'key': f'perfect_attendance_{y}-{m:02d}', 'type': 'perfect_attendance',
                        'title': f'Perfect attendance: {label}',
                        'description': f'Present on all {len(rows)} recorded days in {label}.',
                        'earned_on': max(r.date for r in rows),
                        'evidence': f'{len(rows)} of {len(rows)} days present',
                    })
            summary = _attendance_summary(recs)
            if summary['total_days'] >= TERM_MIN_DAYS and summary['percentage'] >= TERM_THRESHOLD:
                items.append({
                    'key': 'attendance_95', 'type': 'attendance_95',
                    'title': f'{TERM_THRESHOLD}%+ attendance this year',
                    'description': f'Attendance is {summary["percentage"]}% so far this academic year ({ay.name}).',
                    'earned_on': recs[-1].date,
                    'evidence': f'{summary["present"] + summary["late"]} of {summary["total_days"]} days attended',
                })

        # exam scores and ranks (published only)
        scored = [m for m in _published_marks(student).filter(is_absent=False, marks_obtained__isnull=False)
                  .order_by(F('exam__exam_date').desc(nulls_last=True), '-submitted_at')
                  if (_pct(m.marks_obtained, m.exam.max_marks) or 0) >= SCORE_THRESHOLD]
        for m in scored[:MAX_SCORE_BADGES]:
            pct = _pct(m.marks_obtained, m.exam.max_marks)
            items.append({
                'key': f'score_90_{m.exam_id}', 'type': 'score_90',
                'title': f'Scored {pct:g}% in {m.exam.subject.name}',
                'description': f'A score of {SCORE_THRESHOLD}% or more.',
                'earned_on': m.exam.exam_date or (m.submitted_at.date() if m.submitted_at else today),
                'evidence': f'{m.exam.name}: {_num(m.marks_obtained):g}/{_num(m.exam.max_marks):g}',
            })
        for r in _published_results(student).filter(rank__isnull=False, rank__lte=3).order_by('-published_at'):
            items.append({
                'key': f'top_3_rank_{r.id}', 'type': 'top_3_rank',
                'title': f'Class rank {r.rank} in {r.exam_type.name}',
                'description': 'Placed in the top 3 of the class.',
                'earned_on': r.published_at.date() if r.published_at else today,
                'evidence': f'{r.exam_type.name} ({r.academic_year.name}), rank {r.rank}, {_num(r.percentage):g}%',
            })

        # homework streak
        if section is not None:
            hws = list(_homework_for(student, section).order_by('due_date')[:500])
            subs = _subs_for(student, hws)
            best, cur, best_end = 0, 0, None
            for hw in hws:
                sub = subs.get(hw.id)
                if _on_time(sub):
                    cur += 1
                    if cur > best:
                        best, best_end = cur, (sub.submitted_at.date() if sub.submitted_at else hw.due_date)
                elif hw.due_date < today:
                    cur = 0
            if best >= STREAK_MIN:
                items.append({
                    'key': 'homework_streak', 'type': 'homework_streak',
                    'title': f'{best} assignments on time in a row',
                    'description': 'Handed in assignments before the due date without a miss.',
                    'earned_on': best_end, 'evidence': f'Longest on-time streak: {best} assignments',
                })

        items.sort(key=lambda i: i['earned_on'], reverse=True)
        return Response({
            'count': len(items),
            'achievements': items,
            'hint': ('' if items else 'Nothing earned yet. Keep attending, handing in work on time and '
                                       'doing your best in exams: achievements appear here automatically.'),
            'how_it_works': HOW_IT_WORKS,
        })
