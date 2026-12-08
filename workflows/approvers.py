"""
Who may act on an approval step / clearance of a request.

The model defines five approver types (role, specific_user, department, class_teacher,
parent). They are resolved here, in one place, for both the action endpoints and the
queryset that decides which requests an approver can see.
"""
from django.db.models import Q

from accounts.permissions import get_role

ACTIVE_EMPLOYMENT = ('active', 'on_leave')


def _profile(user):
    return getattr(user, 'profile', None)


def _request_students(request_obj):
    return request_obj.students.filter(deleted_at__isnull=True)


def _class_teacher_section_ids(user):
    """Sections for which this login is the (primary or assistant) class teacher."""
    profile = _profile(user)
    if profile is None:
        return []
    from academics.models import ClassTeacher, Section
    ids = set(Section.objects.filter(class_teacher=profile).values_list('id', flat=True))
    ids |= set(ClassTeacher.objects.filter(teacher=profile).values_list('section_id', flat=True))
    return list(ids)


def _headed_department_keys(user):
    """Lower-cased name/code of the department(s) this login heads (active employees only)."""
    from hr.models import EmployeeProfile
    rows = EmployeeProfile.all_objects.filter(
        user=user, is_department_head=True, deleted_at__isnull=True,
        employment_status__in=ACTIVE_EMPLOYMENT, department__isnull=False,
    ).values_list('department__name', 'department__code')
    keys = set()
    for name, code in rows:
        keys.add((name or '').strip().lower())
        keys.add((code or '').strip().lower())
    keys.discard('')
    return keys


def _parent_student_ids(user):
    from academics.models_safety import students_of_parent_profile
    profile = _profile(user)
    if profile is None:
        return []
    return list(students_of_parent_profile(profile).values_list('id', flat=True))


def user_can_act_on_step(user, step, request_obj):
    """True if `user` is a legitimate approver of `step` for `request_obj`."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    kind = step.approver_type
    if kind == 'role':
        role = get_role(user)
        return bool(step.approver_role) and role == step.approver_role
    if kind == 'specific_user':
        return step.approver_user_id is not None and step.approver_user_id == user.pk
    if kind == 'department':
        wanted = (step.department or '').strip().lower()
        return bool(wanted) and wanted in _headed_department_keys(user)
    if kind == 'class_teacher':
        sections = set(_class_teacher_section_ids(user))
        if not sections:
            return False
        return _request_students(request_obj).filter(current_section_id__in=sections).exists()
    if kind == 'parent':
        own = set(_parent_student_ids(user))
        if not own:
            return False
        return _request_students(request_obj).filter(id__in=own).exists()
    return False


def user_can_clear(user, clearance):
    role = get_role(user)
    return bool(role) and role == clearance.clearance_type.clearance_role


def approver_visibility_q(user):
    """
    Q (over Request) matching requests with an open step this user may be the approver of,
    for the queryset visibility rules. `role` steps are handled by the caller.
    """
    q = Q(approvals__status='pending', approvals__approval_step__approver_type='specific_user',
          approvals__approval_step__approver_user=user)
    sections = _class_teacher_section_ids(user)
    if sections:
        q |= Q(approvals__status='pending', approvals__approval_step__approver_type='class_teacher',
               students__current_section_id__in=sections, students__deleted_at__isnull=True)
    keys = _headed_department_keys(user)
    if keys:
        dept = Q()
        for key in keys:
            dept |= Q(approvals__approval_step__department__iexact=key)
        q |= Q(approvals__status='pending', approvals__approval_step__approver_type='department') & dept
    own = _parent_student_ids(user)
    if own:
        q |= Q(approvals__status='pending', approvals__approval_step__approver_type='parent',
               students__id__in=own)
    return q
