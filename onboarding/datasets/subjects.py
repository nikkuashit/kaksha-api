"""Subjects and the classes they are taught in. Natural key: subject code.

The Subject model has only code, name, description and is_active (no core/elective type), so the sheet has no
'type' column. A subject is linked to a class through Grade.subjects for the CURRENT academic year; links are only ever added.
"""
from academics.models import Grade, Subject

from ..registry import Column, Dataset, RowError, register
from . import _academic as acad


def _split(text):
    return [p.strip() for p in (text or '').replace(';', ',').split(',') if p.strip()]


class SubjectsDataset(Dataset):
    key = 'subjects'
    label = 'Subjects'
    description = 'The subjects your school teaches, and optionally which classes they are taught in.'
    feeds = 'Timetable, exams and marks, report cards, homework'
    sheet_name = 'Subjects'
    order = 30
    soft_depends_on = ('classes_sections',)
    natural_key = ('code',)
    module_link = '/admin/subjects'
    columns = (
        Column('code', 'Subject code', required=True, max_length=20, example='EXAMPLE-MATH',
               help='Short unique code, for example MATH. The same code updates that subject.'),
        Column('name', 'Subject name', required=True, max_length=100, example='Mathematics',
               help='Full name of the subject.'),
        Column('grades', 'Classes', lookup='grades', example='Class 5, Class 6',
               aliases=('classes', 'applies_to_classes', 'grade'),
               help='Optional. Classes taught this subject, separated by commas. Added to the current academic year; '
                    'existing links are never removed.'),
        Column('description', 'Description', example='', help='Optional short description.'),
        Column('is_active', 'Active', type='bool', example='Yes', help='Yes or No. Blank keeps the existing value (new subjects are active).'),
    )

    def existing_count(self, organization):
        return Subject.all_objects.filter(organization=organization).count()

    def lookup_values(self, organization):
        year = None
        from academics.models import AcademicYear
        year = AcademicYear.all_objects.filter(organization=organization, is_current=True).first()
        grades = Grade.objects.filter(academic_year=year).values_list('name', flat=True) if year else []
        return {'grades': list(grades)}

    # ------------------------------------------------------------------ grades
    def _target_year(self, ctx):
        return acad.current_year(ctx)

    def _db_grade_keys(self, ctx):
        def build():
            year = self._target_year(ctx)
            if year is None:
                return {}
            out = {}
            for g in Grade.objects.filter(academic_year=year):
                out[acad.grade_key(g.name)] = g
                out[str(g.number)] = g
            return out
        return ctx.memo('db_grade_keys', build)

    def _sheet_grade_keys(self, ctx):
        keys = set()
        for r in ctx.rows('classes_sections'):
            keys.add(acad.grade_key(r.values['grade']))
            if r.values.get('grade_number') is not None:
                keys.add(str(r.values['grade_number']))
        return keys

    def validate_row(self, ctx, row):
        tokens = _split(row.values.get('grades'))
        if not tokens:
            return
        db, sheet = self._db_grade_keys(ctx), self._sheet_grade_keys(ctx)
        for t in tokens:
            k = acad.grade_key(t)
            if k not in db and k not in sheet:
                row.error('grades', f'Class "{t}" was not found. Add it in the Classes and Sections sheet or fix the name.')
        row.scratch['tokens'] = tokens

    def _existing(self, ctx, row):
        return Subject.all_objects.filter(organization=ctx.organization, code__iexact=row.values['code']).first()

    def _fields(self, row):
        fields = {'name': row.values['name']}
        if row.values.get('description') is not None:
            fields['description'] = row.values['description']
        if row.values.get('is_active') is not None:
            fields['is_active'] = row.values['is_active']
        return fields

    def plan_row(self, ctx, row):
        subject = self._existing(ctx, row)
        if subject is None:
            return 'create'
        if any(getattr(subject, k) != v for k, v in self._fields(row).items()):
            return 'update'
        db = self._db_grade_keys(ctx)
        linked = set(subject.grades.values_list('pk', flat=True))
        for t in row.scratch.get('tokens', []):
            g = db.get(acad.grade_key(t))
            if g is None or g.pk not in linked:
                return 'update'
        return 'unchanged'

    def apply_row(self, ctx, row):
        subject = self._existing(ctx, row)
        outcome = 'unchanged'
        if subject is None:
            subject = Subject.all_objects.create(organization=ctx.organization, code=row.values['code'],
                                                 **{'is_active': True, **self._fields(row)})
            outcome = 'created'
        else:
            changed = {k: v for k, v in self._fields(row).items() if getattr(subject, k) != v}
            if changed:
                for k, v in changed.items():
                    setattr(subject, k, v)
                subject.save()
                outcome = 'updated'
        tokens = row.scratch.get('tokens', [])
        if tokens:
            year = acad.current_year(ctx)
            if year is None:
                raise RowError('There is no academic year to link the classes to.')
            for t in tokens:
                grade = acad.find_grade(ctx.organization, year, t, int(acad.grade_key(t)) if acad.grade_key(t).lstrip('-').isdigit() else None)
                if grade is None:
                    raise RowError(f'Class "{t}" does not exist in the current academic year ({year.name}).')
                if not grade.subjects.filter(pk=subject.pk).exists():
                    grade.subjects.add(subject)
                    if outcome == 'unchanged':
                        outcome = 'updated'
        return outcome


register(SubjectsDataset())
