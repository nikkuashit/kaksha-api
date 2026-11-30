#!/usr/bin/env python
"""
Seed realistic ERP demo data for the current academic year.

Run with: pipenv run python seed_erp_data.py  (or: uv run python seed_erp_data.py)

Idempotent - safe to re-run; uses get_or_create throughout and never
touches the pre-existing 2025-2026 data.
"""
import os
import sys
import django
from datetime import date, timedelta
from decimal import Decimal

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kaksha.settings')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
django.setup()

from django.contrib.auth.models import User
from tenants.models import Organization, School
from config.models import ThemeConfig
from accounts.models import UserProfile
from academics.models import (
    AcademicYear, GradeType, Grade, Section, Subject, SchoolSettings,
    Student, ExamType, Exam, StudentMark, GradingScale, GradeRange,
)
from hr.models import Department, Designation, EmployeeProfile
from reports.models import ReportCardTemplate
from fees.models import FeeType, FeeStructure, StudentFee


def step(label):
    print(f"\n=== {label} ===")


step("Organization + School")
org, created = Organization.objects.get_or_create(
    slug='st-vincent-pallotti',
    defaults={
        'name': 'St. Vincent Pallotti School System',
        'email': 'info@svpschoolkorba.edu.in',
        'phone': '+91-7752-000000',
    }
)
print(f"Organization: {org.name} {'(created)' if created else '(exists)'}")

school, created = School.objects.get_or_create(
    organization=org,
    defaults={
        'name': 'St. Vincent Pallotti School Korba',
        'short_name': 'SVPS',
        'email': 'contact@svpschoolkorba.edu.in',
        'phone': '+91-7752-000001',
        'address_line1': 'Pallotti Nagar',
        'city': 'Korba',
        'state': 'Chhattisgarh',
        'postal_code': '495677',
    }
)
print(f"School: {school.name} {'(created)' if created else '(exists)'}")

step("ThemeConfig")
theme, created = ThemeConfig.objects.get_or_create(
    defaults={'primary_color': '#1e3a8a', 'secondary_color': '#64748b'}
)
print(f"ThemeConfig {'(created)' if created else '(exists)'}: primary={theme.primary_color}")

step("Academic Year")
current_year, _ = AcademicYear.objects.get_or_create(
    name='2026-2027',
    defaults={
        'start_date': date(2026, 4, 1),
        'end_date': date(2027, 3, 31),
        'is_current': True,
        'is_active': True,
    }
)
print(f"Current academic year: {current_year.name}")

step("SchoolSettings")
if not SchoolSettings.objects.exists():
    SchoolSettings.objects.create(
        school_name='St. Vincent Pallotti School Korba',
        school_short_name='SVPS',
        email='contact@svpschoolkorba.edu.in',
        phone='+91-7752-000001',
        address='Pallotti Nagar, Korba, Chhattisgarh 495677',
        admission_number_prefix='SVP',
        current_academic_year=current_year,
    )
    print("SchoolSettings created")
else:
    print("SchoolSettings already exists")

step("Subjects")
SUBJECTS = [
    ('English', 'ENG'), ('Hindi', 'HIN'), ('Mathematics', 'MATH'),
    ('Science', 'SCI'), ('Social Studies', 'SST'), ('Computer Science', 'CS'),
]
subjects = {}
for name, code in SUBJECTS:
    subj, created = Subject.objects.get_or_create(code=code, defaults={'name': name})
    subjects[code] = subj
    print(f"Subject: {name} {'(created)' if created else '(exists)'}")

step("Grades for current academic year (mirroring existing GradeType lineup)")
grade_types = list(GradeType.objects.filter(number__gte=1).order_by('number'))
grades = {}
for gt in grade_types:
    grade, created = Grade.objects.get_or_create(
        grade_type=gt, academic_year=current_year,
        defaults={'number': gt.number, 'name': gt.name, 'display_order': gt.number}
    )
    grade.subjects.set(subjects.values())
    grades[gt.number] = grade
    print(f"Grade: {grade.name} ({current_year.name}) {'(created)' if created else '(exists)'}")

step("Departments, Designations, Teachers")
academic_dept, _ = Department.objects.get_or_create(
    code='ACAD', defaults={'name': 'Academic', 'department_type': 'academic'}
)
teacher_desig, _ = Designation.objects.get_or_create(
    code='TCH', defaults={'name': 'Teacher', 'category': 'teaching', 'level': 1}
)

TEACHERS = [
    ('rajesh.verma', 'Rajesh', 'Verma'),
    ('sunita.rao', 'Sunita', 'Rao'),
    ('anil.mehta', 'Anil', 'Mehta'),
]
teacher_profiles = []
for username, first, last in TEACHERS:
    user, created = User.objects.get_or_create(
        username=username,
        defaults={
            'first_name': first, 'last_name': last, 'email': f'{username}@svpschoolkorba.edu.in',
            'is_staff': True,
        }
    )
    if created:
        user.set_password('Teacher@123')
        user.save()

    profile, _ = UserProfile.objects.get_or_create(
        user=user, defaults={'role': 'school_staff'}
    )
    EmployeeProfile.objects.get_or_create(
        user=user,
        defaults={
            'employee_code': f'EMP{username[:3].upper()}01',
            'department': academic_dept,
            'designation': teacher_desig,
            'joining_date': date(2024, 6, 1),
        }
    )
    teacher_profiles.append(profile)
    print(f"Teacher: {first} {last} ({username}) {'(created)' if created else '(exists)'}")

step("Sections (A, B per grade) for current academic year")
sections = {}
for number, grade in grades.items():
    for i, letter in enumerate(['A', 'B']):
        teacher = teacher_profiles[(number + i) % len(teacher_profiles)]
        section, created = Section.objects.get_or_create(
            grade=grade, name=letter, academic_year=current_year,
            defaults={'room_number': f'{number}0{i+1}', 'class_teacher': teacher}
        )
        sections[(number, letter)] = section
        print(f"Section: {grade.name}-{letter} {'(created)' if created else '(exists)'}")

step("Sample students (Grade 5, Section A/B, current year)")
STUDENTS = [
    ('Aarav', 'Sharma', 'male', 'A+'), ('Diya', 'Patel', 'female', 'B+'),
    ('Vihaan', 'Gupta', 'male', 'O+'), ('Ananya', 'Singh', 'female', 'A-'),
    ('Arjun', 'Kumar', 'male', 'AB+'), ('Ishita', 'Reddy', 'female', 'B-'),
]
target_grade = grades[5]

created_students = []
for i, (first, last, gender, blood) in enumerate(STUDENTS):
    section_letter = 'A' if i % 2 == 0 else 'B'
    section = sections[(5, section_letter)]
    admission_number = f"SVP{current_year.start_date.year % 100}{i + 1:03d}"
    student, created = Student.objects.get_or_create(
        first_name=first, last_name=last, academic_year=current_year,
        defaults={
            'admission_number': admission_number,
            'date_of_birth': date(2015, (i % 12) + 1, 10),
            'gender': gender,
            'address_line1': f'{100 + i} Pallotti Nagar',
            'city': 'Korba', 'state': 'Chhattisgarh', 'postal_code': '495677',
            'admission_date': date(2026, 4, 5),
            'blood_group': blood,
            'current_section': section,
            'roll_number': f'5{section_letter}{i+1:02d}',
        }
    )
    created_students.append(student)
    print(f"Student: {first} {last} ({student.admission_number}) {'(created)' if created else '(exists)'}")

step("Grading Scale")
scale, _ = GradingScale.objects.get_or_create(
    name='Standard Grading', defaults={'is_default': True, 'is_active': True}
)
for grade_label, min_p, max_p in [
    ('A+', 90, 100), ('A', 80, 89.99), ('B+', 70, 79.99),
    ('B', 60, 69.99), ('C', 50, 59.99), ('D', 33, 49.99), ('F', 0, 32.99),
]:
    GradeRange.objects.get_or_create(
        grading_scale=scale, grade=grade_label,
        defaults={'min_percentage': Decimal(str(min_p)), 'max_percentage': Decimal(str(max_p))}
    )
print(f"GradingScale: {scale.name}")

step("Exam + Marks (Grade 5, Term 1)")
exam_type, _ = ExamType.objects.get_or_create(
    code='UT1', defaults={'name': 'Unit Test 1', 'default_max_marks': 50}
)
exams = []
for code, subject in subjects.items():
    exam, _ = Exam.objects.get_or_create(
        exam_type=exam_type, academic_year=current_year, grade=target_grade,
        subject=subject, section=None,
        defaults={'max_marks': 50, 'passing_marks': 17, 'exam_date': date(2026, 7, 15), 'is_published': True}
    )
    exams.append(exam)

import random
random.seed(42)
for student in created_students:
    for exam in exams:
        marks = random.randint(28, 49)
        StudentMark.objects.get_or_create(
            exam=exam, student=student,
            defaults={'marks_obtained': marks, 'status': 'submitted'}
        )
print(f"Seeded marks for {len(created_students)} students x {len(exams)} subjects")

step("Report Card Template")
template, created = ReportCardTemplate.objects.get_or_create(
    name='Standard Report Card', defaults={'is_default': True, 'is_active': True}
)
print(f"ReportCardTemplate: {template.name} {'(created)' if created else '(exists)'}")

step("Fees")
tuition_fee_type, _ = FeeType.objects.get_or_create(
    code='TUITION', defaults={'name': 'Tuition Fee', 'frequency': 'quarterly'}
)
structure, _ = FeeStructure.objects.get_or_create(
    academic_year=current_year, grade=target_grade, fee_type=tuition_fee_type,
    defaults={'amount': Decimal('8000.00')}
)
for student in created_students:
    StudentFee.objects.get_or_create(
        student=student, fee_structure=structure, academic_year=current_year,
        defaults={'amount': structure.amount, 'due_date': date(2026, 7, 10)}
    )
print(f"FeeStructure + StudentFee seeded for grade 5, {len(created_students)} students")

print("\nDone. Seeded current academic year:", current_year.name)
