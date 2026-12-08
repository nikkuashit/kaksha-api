"""Helpers shared by the academic datasets (years, grades, sections, subjects, holidays). Not a dataset."""
import re

from academics.models import AcademicYear, Grade, GradeType
from academics.student_import import norm_grade

WELL_KNOWN = {'nursery': -3, 'pre-kg': -2, 'prekg': -2, 'pre kg': -2, 'lkg': -2, 'kg': -1, 'ukg': -1,
              'kindergarten': -1}


def year_key(name):
    return re.sub(r'\s+', ' ', (name or '').strip()).lower()


def year_index(ctx):
    """lower-case year name -> AcademicYear of this school (memoised per run)."""
    return ctx.memo('years', lambda: {
        year_key(y.name): y for y in AcademicYear.all_objects.filter(organization=ctx.organization)})


def current_year(ctx):
    """The DB's current academic year, else the most recent non-completed one, else None."""
    def build():
        years = list(AcademicYear.all_objects.filter(organization=ctx.organization).order_by('-start_date'))
        for y in years:
            if y.is_current:
                return y
        for y in years:
            if y.status != 'completed':
                return y
        return None
    return ctx.memo('current_year', build)


def sheet_year(ctx, name):
    """A valid academic_year row of this upload with that name, else None."""
    key = year_key(name)
    for r in ctx.rows('academic_year'):
        if year_key(r.values.get('name')) == key:
            return r
    return None


def sheet_current_year(ctx):
    for r in ctx.rows('academic_year'):
        if r.values.get('is_current'):
            return r
    return None


def grade_key(text):
    """Normalised grade identity: 'Class 5' / 'std 5' / '5' -> '5'; 'Nursery' -> 'nursery'."""
    t = norm_grade(text)
    return str(int(t)) if re.fullmatch(r'-?\d+', t) else t


def grade_number(ctx, text, explicit=None):
    """Grade.number for a grade name. Order: explicit column, the school's GradeType by name, digits in the name,
    well-known pre-primary names. None if it cannot be decided."""
    if explicit is not None:
        return explicit
    types = ctx.memo('grade_types', lambda: {
        grade_key(g.name): g.number for g in GradeType.all_objects.filter(organization=ctx.organization)})
    key = grade_key(text)
    if key in types:
        return types[key]
    if re.fullmatch(r'-?\d+', key):
        number = int(key)
        return number if -10 <= number <= 15 else None
    m = re.search(r'(\d{1,2})\s*$', key)
    if m:
        return int(m.group(1))
    return WELL_KNOWN.get(key)


def find_grade(organization, year, text, number=None):
    """Existing Grade of ``year`` matching the name/number, or None."""
    grades = list(Grade.objects.filter(academic_year=year, academic_year__organization=organization))
    key = grade_key(text)
    for g in grades:
        if grade_key(g.name) == key:
            return g
    if number is not None:
        for g in grades:
            if g.number == number:
                return g
    for g in grades:
        if str(g.number) == key:
            return g
    return None
