"""Single definition of "which exams apply to this student" for report cards.

An Exam applies to a student when it is
  * set for the student's section (section-specific, grade may be NULL), or
  * set for the student's grade with no section (applies to every section), or
  * school-wide (neither grade nor section set).
"""
from django.db.models import Q


def exams_for_section(academic_year, exam_types, section):
    """Queryset of the Exams of `academic_year`/`exam_types` that apply to `section`."""
    from academics.models import Exam
    qs = Exam.objects.filter(academic_year=academic_year, exam_type__in=exam_types)
    scope = Q(grade__isnull=True, section__isnull=True)
    if section is not None:
        scope |= Q(section=section)
        scope |= Q(grade_id=section.grade_id, section__isnull=True)
    return qs.filter(scope)
