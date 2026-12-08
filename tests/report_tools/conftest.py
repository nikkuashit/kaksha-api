from datetime import date, time, timedelta

import pytest

from academics.models import (
    AcademicYear, Attendance, AttendanceSettings, Grade, GradeType, Section, Student,
)
from tests.bugfix.conftest import anon_client, make_client, org_a, org_b  # noqa: F401
from timetable.models import Period

TODAY = date.today()


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')


def make_school(org, number=5, section_name='A'):
    ay = AcademicYear.objects.create(
        organization=org, name=f'AY-{org.slug}', start_date=date(TODAY.year - 1, 4, 1),
        end_date=date(TODAY.year + 1, 3, 31), status='active', is_current=True)
    gt = GradeType.objects.create(organization=org, number=number, name=f'Class {number}',
                                  short_name=str(number), category='primary')
    grade = Grade.objects.create(grade_type=gt, number=number, name=f'Class {number}', academic_year=ay)
    section = Section.objects.create(grade=grade, name=section_name, academic_year=ay)
    return ay, section


def make_student(org, ay, section, n, **kw):
    return Student.objects.create(
        organization=org, admission_number=f'{org.slug}-{n}', first_name=kw.pop('first_name', f'Stu{n}'),
        last_name='Test', date_of_birth='2015-01-01', gender='male', address_line1='x', city='Korba',
        state='CG', postal_code='495677', admission_date='2020-04-01', current_section=section,
        academic_year=ay, status='active', **kw)


def mark(student, ay, section, day, status, period=None):
    return Attendance.objects.create(student=student, section=section, academic_year=ay, date=day,
                                     status=status, period=period)


def day(offset):
    """A date `offset` days before today."""
    return TODAY - timedelta(days=offset)


@pytest.fixture
def school_a(org_a):
    ay, section = make_school(org_a)
    return org_a, ay, section


@pytest.fixture
def periods(org_a):
    return [Period.all_objects.create(organization=org_a, name=f'P{i}', start_time=time(8 + i, 0),
                                      end_time=time(8 + i, 45), display_order=i) for i in range(1, 5)]


@pytest.fixture
def period_mode(org_a):
    row, _ = AttendanceSettings.all_objects.get_or_create(organization=org_a)
    row.mode = 'period'
    row.save()
    return row
