"""
Class results for the analytics dashboard, computed LIVE from the submitted marks.

``ExamResult`` rows only exist after someone calls ``exam-results/calculate/`` (and ``/publish/`` to show them to
parents), and nothing in the web app does, so a dashboard that read only those rows was empty for every school. The
dashboard is for staff, so it needs no publishing: it uses the same rules as ``ExamResult.calculate_totals`` (submitted
marks only; absent and not-entered marks are left out; section exams plus grade-level exams of the section's class) and
the same grade scale, and ranks students like ``ExamResult.calculate_rank`` (ties share a rank). Nothing is written.
"""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Q


@dataclass
class LiveResult:
    student: object
    exam_type_id: object
    obtained: Decimal
    maximum: Decimal
    percentage: float
    grade: str
    rank: int


class GradeLookup:
    """Grade for a percentage with the school's own scale, loaded once (the order ExamResult.calculate_grade uses):
    default grading system, then the default grading scale's ranges, then the built-in bands."""

    BANDS = ((90, 'A+'), (80, 'A'), (70, 'B+'), (60, 'B'), (50, 'C'), (40, 'D'))

    def __init__(self, organization_id):
        from academics.models import GradingScale, GradingSystem
        self.failed = False
        try:
            self.systems = list(GradingSystem.all_objects.filter(
                organization_id=organization_id, is_default=True, is_active=True).order_by('pk'))
            scale = GradingScale.all_objects.filter(
                organization_id=organization_id, is_default=True, is_active=True).order_by('pk').first()
            self.ranges = list(scale.ranges.order_by('pk')) if scale is not None else []
            self.has_scale = scale is not None
        except Exception:
            # Like ExamResult.calculate_grade: a broken scale leaves the grade blank, it never breaks the dashboard.
            self.failed, self.systems, self.ranges, self.has_scale = True, [], [], False

    def grade(self, percentage):
        if self.failed:
            return ''
        p = Decimal(str(percentage))
        for s in self.systems:
            if s.min_percentage <= p <= s.max_percentage:
                return s.grade_name
        if self.has_scale:
            for r in self.ranges:
                if r.min_percentage <= p <= r.max_percentage:
                    return r.grade
            return ''
        for floor, name in self.BANDS:
            if p >= floor:
                return name
        return 'F'


def section_results(section, academic_year, exam_type_id=None):
    """One LiveResult per (active student of the section, exam type) that has submitted marks, ranked per exam type."""
    from academics.models import Student, StudentMark
    if academic_year is None:
        return []
    student_ids = list(Student.objects.filter(current_section=section, status='active').values_list('id', flat=True))
    marks = (StudentMark.objects
             .filter(student_id__in=student_ids, exam__academic_year=academic_year, status='submitted')
             .filter(Q(exam__section=section) | Q(exam__section__isnull=True, exam__grade_id=section.grade_id))
             .exclude(is_absent=True).exclude(marks_obtained__isnull=True))
    if exam_type_id:
        marks = marks.filter(exam__exam_type_id=exam_type_id)
    totals = defaultdict(lambda: [Decimal('0'), Decimal('0')])
    for student_id, type_id, obtained, maximum in marks.values_list(
            'student_id', 'exam__exam_type_id', 'marks_obtained', 'exam__max_marks'):
        cell = totals[(student_id, type_id)]
        cell[0] += obtained
        cell[1] += maximum
    students = {s.id: s for s in Student.objects.filter(id__in={k[0] for k in totals})}
    lookup = GradeLookup(academic_year.organization_id)
    results = []
    for (student_id, type_id), (obtained, maximum) in totals.items():
        if maximum <= 0:
            continue
        percentage = float(obtained / maximum * 100)
        results.append(LiveResult(students[student_id], type_id, obtained, maximum, percentage,
                                  lookup.grade(obtained / maximum * 100), 0))
    by_type = defaultdict(list)
    for r in results:
        by_type[r.exam_type_id].append(r)
    for group in by_type.values():
        group.sort(key=lambda r: (-r.obtained, -r.percentage))
        prev = None
        for index, r in enumerate(group, start=1):
            r.rank = prev.rank if prev is not None and r.obtained == prev.obtained else index
            prev = r
    return results
