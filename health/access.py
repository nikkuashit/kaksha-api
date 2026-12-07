"""
Who may see which part of a student's health data. Single source of truth.

Levels returned by `access_level(request, student)`:

    'full'     school admin (can_manage_health): everything, read + write
    'summary'  teacher who teaches this student's section: summary only
    'parent'   guardian with an active portal link to this child
    None       nobody else (other staff, students, drivers, other parents)

Drivers have their own narrow endpoint (trip emergency summary).
"""
from accounts.permissions import PARENT, SCHOOL_STAFF, get_role, is_school_admin


def can_manage_health(user):
    """School admin. A nurse role / `health_access` flag on EmployeeProfile does
    not exist yet (checked: no such field), so only admins manage health data.
    When the roles workstream adds it, extend this one function."""
    if is_school_admin(user):
        return True
    return False


def teaches_section(user, section):
    """Class teacher (Section.class_teacher or ClassTeacher) or active subject
    teacher of the section."""
    from academics.models import ClassTeacher, SubjectTeacher
    profile = getattr(user, 'profile', None)
    if profile is None or section is None:
        return False
    if section.class_teacher_id == profile.id:
        return True
    if ClassTeacher.objects.filter(section=section, teacher=profile).exists():
        return True
    return SubjectTeacher.objects.filter(
        section=section, teacher=profile, is_active=True).exists()


def is_class_teacher_of(user, section):
    from academics.models import ClassTeacher
    profile = getattr(user, 'profile', None)
    if profile is None or section is None:
        return False
    return (section.class_teacher_id == profile.id
            or ClassTeacher.objects.filter(section=section, teacher=profile).exists())


def parent_link(user, student):
    """The user's active guardian link to `student`, or None. Cut off when the
    guardian is inactive, the link is end-dated or portal access is off, or the
    student is soft-deleted. getattr() so it works whatever the schema has."""
    from academics.models import StudentParent
    from django.utils import timezone
    if getattr(student, 'deleted_at', None) is not None or getattr(student, 'is_deleted', False):
        return None
    links = StudentParent.objects.filter(
        student=student, parent__user_profile__user=user,
        parent__is_active=True, parent__organization_id=student.organization_id,
    ).select_related('parent')
    today = timezone.localdate()
    for link in links:
        end = getattr(link, 'end_date', None)
        if end is not None and end <= today:
            continue
        if not getattr(link, 'portal_access', True):
            continue
        return link
    return None


def access_level(request, student):
    user = request.user
    org = getattr(request, 'organization', None)
    if org is None or student.organization_id != org.id:
        return None
    role = get_role(user)
    if can_manage_health(user):
        return 'full'
    if role == PARENT:
        return 'parent' if parent_link(user, student) else None
    if role == SCHOOL_STAFF and teaches_section(user, student.current_section):
        return 'summary'
    return None
