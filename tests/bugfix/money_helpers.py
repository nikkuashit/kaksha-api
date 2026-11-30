"""Builders shared by the tests/bugfix/test_money_*.py files."""
import itertools
from datetime import date, timedelta
from decimal import Decimal

from academics.models import AcademicYear, Grade, Parent, Section, Student, StudentParent

_n = itertools.count(1)


def make_year(org):
    return AcademicYear.objects.create(
        organization=org, name=f'2026-{next(_n)}', start_date=date(2026, 4, 1),
        end_date=date(2027, 3, 31), status='active',
    )


def make_grade(year, number=None):
    number = number or next(_n) % 12 + 1
    return Grade.objects.create(academic_year=year, number=number, name=f'Class {number}-{next(_n)}')


def make_section(grade):
    return Section.objects.create(grade=grade, name='A', academic_year=grade.academic_year)


def make_student(org, section=None, user_profile=None, **kw):
    n = next(_n)
    return Student.objects.create(
        organization=org, admission_number=f'ADM{n}', first_name=f'Kid{n}', last_name='Test',
        date_of_birth=date(2015, 1, 1), gender='male', address_line1='x', city='c', state='s',
        postal_code='1', admission_date=date(2024, 4, 1), current_section=section,
        user_profile=user_profile, **kw,
    )


def link_parent(org, parent_profile, student, primary=True):
    parent, _ = Parent.objects.get_or_create(
        user_profile=parent_profile,
        defaults=dict(organization=org, first_name='Par', last_name='Ent', relation='father',
                      email='par@example.com', phone='9999999999', address_line1='x',
                      city='c', state='s', postal_code='1'),
    )
    StudentParent.objects.get_or_create(student=student, parent=parent, defaults={'is_primary': primary})
    return parent


def make_fee(org, student=None, amount='1000.00', year=None, grade=None):
    from fees.models import FeeType, FeeStructure, StudentFee
    year = year or make_year(org)
    grade = grade or make_grade(year)
    section = make_section(grade)
    student = student or make_student(org, section)
    ft = FeeType.objects.create(organization=org, name='Tuition', code=f'T{next(_n)}')
    fs = FeeStructure.objects.create(fee_type=ft, academic_year=year, grade=grade, amount=Decimal(amount))
    return StudentFee.objects.create(
        student=student, fee_structure=fs, academic_year=year, amount=Decimal(amount),
        final_amount=Decimal(amount), due_date=date.today() + timedelta(days=10),
    )
