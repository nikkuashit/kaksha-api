"""Builders shared by tests/bugfix/test_acad_people_*.py (plain functions, no fixtures)."""
import itertools
from datetime import date

from academics.models import (
    AcademicYear, Grade, Section, Student, Parent, StudentParent, Subject,
)

_n = itertools.count(1)


def make_year(org, name=None, current=True):
    n = next(_n)
    return AcademicYear.all_objects.create(
        organization=org, name=name or f'20{n:02d}-{n + 1:02d}',
        start_date=date(2025, 6, 1), end_date=date(2026, 5, 31), is_current=current,
    )


def make_section(org, year=None, number=None, name='A'):
    n = number if number is not None else next(_n)
    year = year or make_year(org)
    grade = Grade.objects.create(number=n % 15, name=f'Grade {n}', academic_year=year)
    return Section.objects.create(grade=grade, name=name, academic_year=year)


def make_student(org, section=None, adm=None, year=None, **kw):
    n = next(_n)
    section = section or make_section(org)
    return Student.all_objects.create(
        organization=org, current_section=section, academic_year=section.academic_year,
        admission_number=adm or f'ADM{n:04d}', roll_number=str(n),
        first_name='Stu', last_name=f'D{n}', date_of_birth=date(2015, 1, 1), gender='male',
        address_line1='x', city='c', state='s', postal_code='1', admission_date=date(2020, 6, 1),
        status='active', **kw,
    )


def make_parent(org, profile=None, **kw):
    n = next(_n)
    data = dict(first_name='Par', last_name=f'P{n}', relation='father', email=f'par{n}@example.com',
                phone=f'90000{n:05d}', address_line1='x', city='c', state='s', postal_code='1',
                is_active=True)
    data.update(kw)
    return Parent.all_objects.create(organization=org, user_profile=profile, **data)


def link(student, parent, primary=True):
    return StudentParent.objects.create(student=student, parent=parent, is_primary=primary)


def make_subject(org, code=None):
    n = next(_n)
    return Subject.all_objects.create(organization=org, name=f'Sub{n}', code=code or f'S{n}')
