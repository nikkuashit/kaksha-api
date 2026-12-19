"""
Keep the per-student ``ExamResult`` rows (what parents, students and the report card rank read) in step with the marks.

Nothing in the web app ever called ``exam-results/calculate/`` and ``/publish/``, so those rows never existed and
parents saw no results even after the school published an exam. Publishing an exam now does it: for the exam's
section (or every section of its class, for a class-wide exam) it works out each student's total, percentage and grade
for that exam TYPE from the submitted marks, publishes the row, and ranks the section. It is safe to repeat.
"""
from django.db import transaction
from django.utils import timezone


def _sections(exam):
    from .models import Section
    if exam.section_id:
        return [exam.section]
    return list(Section.objects.filter(grade_id=exam.grade_id, academic_year=exam.academic_year, is_active=True))


def sync_exam_results(exam, publish=True):
    """Compute and (by default) publish the results of ``exam``'s exam type for its section(s). -> rows written."""
    from .models import ExamResult, Student
    written = 0
    now = timezone.now()
    with transaction.atomic():
        for section in _sections(exam):
            rows = []
            for student in Student.objects.filter(current_section=section, status='active'):
                probe = ExamResult(student=student, exam_type=exam.exam_type, academic_year=exam.academic_year, section=section)
                probe.calculate_totals()
                if probe.total_max_marks <= 0:               # nothing marked for this student: no result row
                    continue
                result, _ = ExamResult.objects.get_or_create(
                    student=student, exam_type=exam.exam_type, academic_year=exam.academic_year, defaults={'section': section})
                result.section = section
                if publish and not result.is_published:
                    result.is_published, result.published_at = True, now
                result.save()                                  # totals, percentage and grade are recalculated on save
                rows.append(result)
                written += 1
            if rows:
                rows[0].calculate_rank()
    return written
