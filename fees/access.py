"""
Who may see which student's data (shared by fees, certificates, notifications).

Parents are linked to students through academics.Parent.students (the
StudentParent junction); a student user owns the Student whose
`user_profile` points at them. The old `profile.linked_students` attribute
does not exist.
"""
from accounts.permissions import get_role
from academics.models import Student


def linked_students(user):
    """Student queryset the user may access as a parent/student. Empty otherwise."""
    role = get_role(user)
    profile = getattr(user, 'profile', None)
    if profile is None:
        return Student.all_objects.none()
    if role == 'parent':
        from academics.models_safety import students_of_parent_profile
        return students_of_parent_profile(profile)
    if role == 'student':
        return Student.all_objects.filter(user_profile=profile, deleted_at__isnull=True)
    return Student.all_objects.none()


def linked_student_ids(user):
    return list(linked_students(user).values_list('pk', flat=True))
