"""Who may see/write which behaviour entries. Single source of truth."""
from accounts.permissions import (
    COUNSELLOR_ROLES, PARENT, SCHOOL_STAFF, get_role, is_group_viewer,
)
from health.access import parent_link, teaches_section

STAFF_WRITABLE_TYPES = ('discipline', 'parent_contact', 'achievement', 'other')


def is_counsellor_or_admin(user):
    if is_group_viewer(user):
        return False
    return get_role(user) in COUNSELLOR_ROLES


def level_for(request, student):
    """'full' (admin/counsellor), 'teacher', 'parent' or None."""
    user = request.user
    org = getattr(request, 'organization', None)
    if org is None or student.organization_id != org.id:
        return None
    role = get_role(user)
    if role in COUNSELLOR_ROLES:
        return 'full'
    if role == SCHOOL_STAFF and teaches_section(user, student.current_section):
        return 'teacher'
    if role == PARENT and parent_link(user, student):
        return 'parent'
    return None


def teacher_section_ids(user):
    """Ids of sections this teacher is class teacher or active subject teacher of."""
    from academics.models import ClassTeacher, Section, SubjectTeacher
    profile = getattr(user, 'profile', None)
    if profile is None:
        return []
    ids = set(Section.objects.filter(class_teacher=profile).values_list('id', flat=True))
    ids |= set(ClassTeacher.objects.filter(teacher=profile).values_list('section_id', flat=True))
    ids |= set(SubjectTeacher.objects.filter(teacher=profile, is_active=True).values_list('section_id', flat=True))
    return list(ids)
