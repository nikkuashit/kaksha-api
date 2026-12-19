"""Create / refresh the per-student exam results of every PUBLISHED exam (run once for exams published before results
were synced automatically; safe to repeat)."""
from django.core.management.base import BaseCommand

from academics.models import Exam
from academics.results_sync import sync_exam_results


class Command(BaseCommand):
    help = 'Compute and publish ExamResult rows for exams that are already published.'

    def handle(self, *args, **options):
        seen, rows = set(), 0
        for exam in Exam.objects.filter(is_published=True).select_related('exam_type', 'academic_year', 'section', 'grade'):
            key = (exam.exam_type_id, exam.academic_year_id, exam.section_id or exam.grade_id)
            if key in seen:
                continue
            seen.add(key)
            rows += sync_exam_results(exam)
        self.stdout.write(f'{rows} result rows written for {len(seen)} exam type/section groups')
