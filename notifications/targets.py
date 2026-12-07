"""
Who to notify, using the REAL relations (never `profile.linked_students` or
`student.current_class`, which do not exist):

    parent user  -> academics.Parent.user_profile -> Parent.students (StudentParent)
    student      -> Student.current_section (-> Section.grade)

All helpers are school-aware: FCM topics are global across every Firebase
project user, so topic names are namespaced with the school's slug.
"""
import re

from accounts.models import UserProfile
from academics.models import Parent, Student, Section

TOPIC_RE = re.compile(r'^[A-Za-z0-9_.~%-]{1,100}$')

PARENT_TOPICS = ('all_parents', 'announcements')
STAFF_TOPICS = ('staff', 'announcements')


def scoped_topic(organization, topic):
    """FCM topic name namespaced by school, e.g. 'school-a__all_parents'."""
    prefix = organization.slug if organization is not None else 'platform'
    return f'{prefix}__{topic}'


def parent_user_ids_of_students(students):
    """User ids of parents linked to the given Student queryset."""
    # Only guardians who still have portal access to the child (not ended, not revoked).
    from academics.models import StudentParent
    from academics.models_safety import relationship_active_q
    parent_ids = StudentParent.objects.filter(
        relationship_active_q(), portal_access=True, student__in=students,
        student__deleted_at__isnull=True,
    ).values('parent_id')
    return list(
        Parent.all_objects.filter(pk__in=parent_ids, user_profile__isnull=False, deleted_at__isnull=True)
        .values_list('user_profile__user_id', flat=True).distinct()
    )


def parent_user_ids(organization):
    """User ids of every parent profile of one school (none if no school)."""
    if organization is None:
        return []
    return list(
        UserProfile.objects.filter(role='parent', organization=organization)
        .values_list('user_id', flat=True)
    )


def parent_children(user):
    """Students linked to a parent user."""
    profile = getattr(user, 'profile', None)
    if profile is None:
        return Student.all_objects.none()
    from academics.models_safety import students_of_parent_profile
    return students_of_parent_profile(profile)


def parent_class_topics(user):
    """`class_<section id>` topic names for the parent's children."""
    section_ids = parent_children(user).exclude(
        current_section__isnull=True
    ).values_list('current_section_id', flat=True).distinct()
    return [f'class_{sid}' for sid in section_ids]


def allowed_topics_for(user):
    """Callable-free description of what the user may subscribe to:
    returns (exact_topics, extra_check) for role-based validation."""
    from accounts.permissions import get_role
    role = get_role(user)
    if role == 'parent':
        return set(PARENT_TOPICS) | set(parent_class_topics(user))
    if role == 'student':
        return {'announcements'}
    if role in ('school_staff', 'school_admin'):
        return set(STAFF_TOPICS)
    if role == 'super_admin':
        return {'admin', 'announcements', 'staff'}
    return {'announcements'}
