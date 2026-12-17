"""Rules and helpers for student leave: coverage checks, scoping, overlap, notifications.

`leave_covers(student, day)` is the one answer to "is this child on APPROVED leave that day?". The
notification hub uses it (see apps.py) and so does the attendance roster (`on_leave`). It never
changes attendance marks: a teacher still decides whether to mark the day Absent or Excused.
"""
import logging
from datetime import timedelta

from django.utils import timezone

from academics.models import ClassTeacher, Parent, Section, Student
from .models import StudentLeaveRequest

logger = logging.getLogger(__name__)

MAX_SPAN_DAYS = 30
MAX_PAST_DAYS = 7
MAX_FUTURE_DAYS = 365
MAX_ATTACHMENT_MB = 5
ATTACHMENT_EXTENSIONS = ('.pdf', '.jpg', '.jpeg', '.png', '.webp')


# --------------------------------------------------------------------------- coverage

def _approved(organization_id):
    return StudentLeaveRequest.all_objects.filter(
        organization_id=organization_id, status=StudentLeaveRequest.APPROVED, deleted_at__isnull=True)


def leave_covers(student, day):
    """True when an APPROVED request covers `student` on `day` (a half day counts as covered)."""
    student_id = getattr(student, 'pk', student)
    org_id = getattr(student, 'organization_id', None)
    qs = StudentLeaveRequest.all_objects.filter(
        student_id=student_id, status=StudentLeaveRequest.APPROVED, deleted_at__isnull=True,
        from_date__lte=day, to_date__gte=day)
    if org_id is not None:
        qs = qs.filter(organization_id=org_id)
    return qs.exists()


def covered_student_ids(organization, day, student_ids=None):
    """Set of student ids (str) on approved leave on `day`; one query for any number of students."""
    if organization is None or day is None:
        return set()
    qs = _approved(getattr(organization, 'pk', organization)).filter(from_date__lte=day, to_date__gte=day)
    if student_ids is not None:
        qs = qs.filter(student_id__in=list(student_ids))
    return {str(s) for s in qs.values_list('student_id', flat=True)}


def approved_leave_checker(student, day):
    """Registered with notifications.hub.leave (see apps.py)."""
    return leave_covers(student, day)


# --------------------------------------------------------------------------- scoping

def teacher_section_ids(profile):
    """Sections this teacher is class teacher of (Section.class_teacher or a ClassTeacher row)."""
    if profile is None:
        return set()
    ids = set(ClassTeacher.objects.filter(teacher=profile).values_list('section_id', flat=True))
    ids |= set(Section.objects.filter(class_teacher=profile).values_list('pk', flat=True))
    return ids


def guardian_of(request, user):
    """The Parent row behind a parent login (None for the e-mail/phone fallback)."""
    profile = getattr(user, 'profile', None)
    org = getattr(request, 'organization', None)
    if profile is None or org is None:
        return None
    return Parent.all_objects.filter(user_profile=profile, organization=org, deleted_at__isnull=True).first()


# --------------------------------------------------------------------------- overlap

def find_overlap(student, from_date, to_date, half_day, session, exclude_pk=None):
    """Active requests of the student that clash with these dates.

    A morning half day and an afternoon half day on the same date do not clash.
    Returns (identical, clashing): `identical` is an active request with exactly the same dates and
    half-day setting (the caller merges into it), `clashing` the other overlapping ones.
    """
    qs = StudentLeaveRequest.all_objects.filter(
        student=student, organization_id=student.organization_id, deleted_at__isnull=True,
        status__in=StudentLeaveRequest.ACTIVE_STATUSES, from_date__lte=to_date, to_date__gte=from_date)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    identical, clashing = None, []
    for r in qs.order_by('created_at'):
        if r.from_date == from_date and r.to_date == to_date and r.half_day == half_day \
                and (r.session or '') == (session or ''):
            identical = identical or r
        elif half_day and r.half_day and r.from_date == r.to_date == from_date == to_date \
                and r.session != session:
            continue
        else:
            clashing.append(r)
    return identical, clashing


def date_window(today=None):
    today = today or timezone.localdate()
    return today - timedelta(days=MAX_PAST_DAYS), today + timedelta(days=MAX_FUTURE_DAYS)


# --------------------------------------------------------------------------- notifications

def _span_text(req):
    f, t = req.from_date, req.to_date
    fmt = lambda d: f'{d.day} {d.strftime("%b")}'  # noqa: E731
    return fmt(f) if f == t else f'{fmt(f)} - {fmt(t)}'


def notify_teachers_of_request(req):
    """In-app (+ push when configured) notice to the class teacher(s) of the student's section."""
    try:
        section = req.student.current_section
        if section is None:
            return
        profile_ids = set(ClassTeacher.objects.filter(section=section).values_list('teacher_id', flat=True))
        if section.class_teacher_id:
            profile_ids.add(section.class_teacher_id)
        from accounts.models import UserProfile
        user_ids = list(UserProfile.objects.filter(pk__in=profile_ids, organization_id=req.organization_id)
                        .values_list('user_id', flat=True))
        if not user_ids:
            return
        from notifications.push import notify_and_push
        notify_and_push(
            user_ids, req.organization, 'New leave request',
            f'{req.student.full_name} - leave request for {_span_text(req)}.',
            event_type='student_leave_submitted', related_model='student_leave.StudentLeaveRequest',
            related_object_id=req.pk, data={'route': '/staff/student-leave'})
    except Exception:  # a notice problem must never fail the request
        logger.exception('Could not notify the class teacher of a leave request')


def notify_parents_of_decision(req):
    """In-app (+ push) notice to the child's guardians with portal access."""
    try:
        from notifications.push import notify_and_push
        from notifications.targets import parent_user_ids_of_students
        user_ids = parent_user_ids_of_students(Student.all_objects.filter(pk=req.student_id))
        if req.requested_by_id and req.requested_by_id not in user_ids and req.guardian_id:
            user_ids.append(req.requested_by_id)
        if not user_ids:
            return
        word = 'approved' if req.status == StudentLeaveRequest.APPROVED else 'rejected'
        notify_and_push(
            user_ids, req.organization, f'Leave {word}',
            f'Leave for {req.student.full_name} ({_span_text(req)}) was {word}.',
            event_type='student_leave_decided', related_model='student_leave.StudentLeaveRequest',
            related_object_id=req.pk, data={'route': '/parent/leave'})
    except Exception:
        logger.exception('Could not notify the guardian of a leave decision')
