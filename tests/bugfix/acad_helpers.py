"""Small builders for the academics-exams bug-fix tests (rows owned by one school)."""
import itertools
from datetime import date
from decimal import Decimal

from academics.models import (
    AcademicYear, Desk, Exam, ExamType, Grade, RoomLayout, Section, Student,
    StudentMark, Subject,
)

_n = itertools.count(1)


def make_year(org, name=None, current=False):
    n = next(_n)
    return AcademicYear.all_objects.create(
        organization=org, name=name or f'20{n:02d}-{n + 1:02d}',
        start_date=date(2025, 6, 1), end_date=date(2026, 5, 31), is_current=current)


def make_grade(org, year=None, number=5):
    year = year or make_year(org)
    return Grade.objects.create(academic_year=year, number=number, name=f'Class {number}')


def make_section(org, grade=None, name='A', layout=None):
    grade = grade or make_grade(org)
    return Section.objects.create(grade=grade, academic_year=grade.academic_year, name=name,
                                  room_layout=layout)


def make_student(org, section=None, adm=None, roll='1', **kw):
    n = next(_n)
    return Student.all_objects.create(
        organization=org, current_section=section,
        academic_year=section.academic_year if section else None,
        admission_number=adm or f'ADM{n}', roll_number=roll,
        first_name=f'First{n}', last_name='Student', date_of_birth=date(2015, 1, 1),
        gender='male', address_line1='x', city='x', state='x', postal_code='1',
        admission_date=date(2024, 6, 1), status='active', **kw)


def make_subject(org, code=None):
    n = next(_n)
    return Subject.all_objects.create(organization=org, name=f'Subj{n}', code=code or f'S{n}')


def make_exam_type(org, code=None):
    n = next(_n)
    return ExamType.all_objects.create(organization=org, name=f'Type{n}', code=code or f'T{n}',
                                       default_max_marks=Decimal('100'))


def make_exam(org, section=None, grade=None, subject=None, exam_type=None, year=None,
              max_marks=100, **kw):
    section = section
    grade = grade or (section.grade if section else make_grade(org))
    year = year or grade.academic_year
    return Exam.objects.create(
        exam_type=exam_type or make_exam_type(org), academic_year=year, grade=grade,
        section=section, subject=subject or make_subject(org), max_marks=Decimal(max_marks), **kw)


def make_mark(exam, student, marks, **kw):
    kw.setdefault('status', 'submitted')
    return StudentMark.objects.create(exam=exam, student=student, marks_obtained=marks, **kw)


def make_layout(org, rows=2, columns=2, desks=True):
    n = next(_n)
    layout = RoomLayout.all_objects.create(organization=org, name=f'Room{n}', rows=rows, columns=columns)
    made = []
    if desks:
        for r in range(1, rows + 1):
            for c in range(1, columns + 1):
                made.append(Desk.objects.create(room_layout=layout, row=r, column=c, capacity=2))
    return layout, made
