"""Classes (grades) and their sections, one row per section. Natural key: academic year + class + section."""
from academics.models import Grade, GradeType, RoomLayout, Section
from accounts.models import UserProfile
from hr.models import EmployeeProfile

from ..registry import Column, Dataset, RowError, register
from . import _academic as acad

STAFF_ROLES = ('school_staff', 'school_admin')


class ClassesSectionsDataset(Dataset):
    key = 'classes_sections'
    label = 'Classes and sections'
    description = 'One row per section (for example Class 5 - A). Classes are created automatically from the rows.'
    feeds = 'Students, timetable, attendance, exams, fees'
    sheet_name = 'Classes and Sections'
    order = 20
    depends_on = ('academic_year',)
    soft_depends_on = ('rooms', 'staff')     # ordering only: a teacher / room may also come from the database
    natural_key = ('academic_year', 'grade', 'section')
    module_link = '/admin/classes'
    columns = (
        Column('academic_year', 'Academic year', lookup='years', example='EXAMPLE 2025-26',
               help='Name of the academic year. Blank means the current year (or the one marked current in the Academic Years sheet).'),
        Column('grade', 'Class', required=True, lookup='grades', max_length=100, example='Class 5',
               aliases=('grade', 'standard', 'class_name', 'grade_name'),
               help='Class name, for example Class 5, 5, Nursery, KG. A new class is created if it does not exist.'),
        Column('grade_number', 'Class number', type='int', min_value=-10, max_value=15, example='5',
               help='Only needed for unusual class names. 1-12 for Class 1-12, -3 Nursery, -2 Pre-KG, -1 KG.'),
        Column('section', 'Section', required=True, max_length=10, example='A',
               help='Section name, for example A. Up to 10 characters.'),
        Column('class_teacher', 'Class teacher', max_length=150, aliases=('class_teacher_code', 'teacher'), example='',
               help='Employee code or username of the class teacher. If the teacher is not in Kaksha yet, this is skipped with a note.'),
        Column('room_number', 'Room number', max_length=50, example='101',
               help='Room name or number (free text).'),
        Column('room_layout', 'Room layout', lookup='layouts', max_length=100, example='',
               help='Name of a seating layout / room (see the Rooms sheet). Blank leaves it as is.'),
    )

    # ------------------------------------------------------------------ lookups
    def existing_count(self, organization):
        return Section.objects.filter(academic_year__organization=organization, is_default=False).count()

    def lookup_values(self, organization):
        grades = Grade.objects.filter(academic_year__organization=organization).values_list('name', flat=True)
        types = GradeType.all_objects.filter(organization=organization).values_list('name', flat=True)
        from academics.models import AcademicYear
        years = AcademicYear.all_objects.filter(organization=organization).values_list('name', flat=True)
        layouts = RoomLayout.all_objects.filter(organization=organization, is_active=True).values_list('name', flat=True)
        return {'grades': [*grades, *types], 'years': list(years), 'layouts': list(layouts)}

    def _teachers(self, ctx):
        def build():
            index = {}
            for p in UserProfile.objects.filter(organization=ctx.organization, role__in=STAFF_ROLES).select_related('user'):
                index.setdefault(p.user.username.lower(), p)
            for e in EmployeeProfile.all_objects.filter(organization=ctx.organization).select_related('user'):
                profile = UserProfile.objects.filter(user=e.user, organization=ctx.organization).first()
                if profile is not None and profile.role in STAFF_ROLES:     # a clerk / nurse cannot be a class teacher
                    index[e.employee_code.lower()] = profile
            return index
        return ctx.memo('teachers', build)

    def _layouts(self, ctx):
        return ctx.memo('layouts', lambda: {
            r.name.lower(): r for r in RoomLayout.all_objects.filter(organization=ctx.organization)})

    def _sheet_teachers(self, ctx):
        """Employee codes (lower) of teacher-capable staff rows in this workbook (the sheet is applied first)."""
        return ctx.memo('sheet_teachers', lambda: {
            r.values['employee_code'].lower() for r in ctx.rows('staff')
            if (r.values.get('role') or 'school_staff') in STAFF_ROLES})

    def _sheet_rooms(self, ctx):
        return ctx.memo('sheet_rooms', lambda: {r.values['name'].lower() for r in ctx.rows('rooms')})

    # ------------------------------------------------------------------ resolution
    def _year_name(self, ctx, row):
        """-> (name, error). Resolves against this workbook first, then the database."""
        text = row.values.get('academic_year')
        if text:
            if acad.sheet_year(ctx, text) is not None or acad.year_key(text) in acad.year_index(ctx):
                return text, None
            return None, (f'Academic year "{text}" was not found. Add it in the Academic Years sheet or fix the name.')
        current = acad.sheet_current_year(ctx)
        if current is not None:
            return current.values['name'], None
        db = acad.current_year(ctx)
        if db is not None:
            return db.name, None
        return None, 'No academic year is set up yet. Add one in the Academic Years sheet first.'

    def natural_key_of(self, ctx, row):
        name, _ = self._year_name(ctx, row)
        return (acad.year_key(name), acad.grade_key(row.values['grade']), row.values['section'].lower()) if name else None

    def validate_row(self, ctx, row):
        name, err = self._year_name(ctx, row)
        if err:
            row.error('academic_year', err)
            return
        row.scratch['year_name'] = name
        year = acad.year_index(ctx).get(acad.year_key(name))
        explicit = row.values.get('grade_number')
        number = None
        if year is not None:
            g = acad.find_grade(ctx.organization, year, row.values['grade'], explicit)
            number = g.number if g else None
        if number is None:
            number = acad.grade_number(ctx, row.values['grade'], explicit)
        if number is None:
            row.error('grade_number', f'Could not work out the class number for "{row.values["grade"]}". '
                                      'Fill the Class number column (1-12, or -3 Nursery, -2 Pre-KG, -1 KG).')
        row.scratch['number'] = number

        teacher = row.values.get('class_teacher')
        if teacher and self._teachers(ctx).get(teacher.lower()) is None:
            if teacher.lower() in self._sheet_teachers(ctx):
                row.scratch['pending_teacher'] = True     # staff row of this workbook: exists by apply time
            else:
                row.warn('class_teacher', f'Teacher "{teacher}" was not found in Kaksha. The class teacher is left unchanged; '
                                          'import the staff first and upload again.')
        layout = row.values.get('room_layout')
        if layout and self._layouts(ctx).get(layout.lower()) is None:
            if layout.lower() in self._sheet_rooms(ctx):
                row.scratch['pending_layout'] = True      # room row of this workbook
            else:
                row.warn('room_layout', f'Room layout "{layout}" does not exist. It is ignored.')

    # ------------------------------------------------------------------ plan / apply
    def _section_fields(self, ctx, row):
        fields = {}
        teacher = row.values.get('class_teacher')
        if teacher and self._teachers(ctx).get(teacher.lower()) is not None:
            fields['class_teacher'] = self._teachers(ctx)[teacher.lower()]
        if row.values.get('room_number'):
            fields['room_number'] = row.values['room_number']
        layout = row.values.get('room_layout')
        if layout and self._layouts(ctx).get(layout.lower()) is not None:
            fields['room_layout'] = self._layouts(ctx)[layout.lower()]
        return fields

    def plan_row(self, ctx, row):
        year = acad.year_index(ctx).get(acad.year_key(row.scratch['year_name']))
        if year is None:
            return 'create'
        grade = acad.find_grade(ctx.organization, year, row.values['grade'], row.scratch['number'])
        if grade is None:
            return 'create'
        section = Section.objects.filter(grade=grade, academic_year=year, name__iexact=row.values['section']).first()
        if section is None:
            return 'create'
        changed = {k: v for k, v in self._section_fields(ctx, row).items() if getattr(section, k) != v}
        pending = row.scratch.get('pending_teacher') or row.scratch.get('pending_layout')
        return 'update' if changed or pending else 'unchanged'   # a pending link does not exist in the database yet

    def apply_row(self, ctx, row):
        from academics.models import AcademicYear
        year = AcademicYear.all_objects.filter(organization=ctx.organization,
                                               name__iexact=row.scratch['year_name']).first()
        if year is None:
            raise RowError(f'Academic year "{row.scratch["year_name"]}" does not exist (its row may have failed).')
        number = row.scratch['number']
        grade = acad.find_grade(ctx.organization, year, row.values['grade'], number)
        created = False
        if grade is None:
            text = row.values['grade']
            name = f'Class {text.strip()}' if text.strip().isdigit() else text
            gt = GradeType.all_objects.filter(organization=ctx.organization, number=number).first()
            grade = Grade(academic_year=year, number=number, name=name[:100], grade_type=gt)
            grade.save()
            created = True
        fields = self._section_fields(ctx, row)
        section = Section.objects.filter(grade=grade, academic_year=year, name__iexact=row.values['section']).first()
        if section is None:
            Section.objects.create(grade=grade, academic_year=year, name=row.values['section'], **fields)
            return 'created'
        changed = {k: v for k, v in fields.items() if getattr(section, k) != v}
        if not changed:
            return 'unchanged'
        for k, v in changed.items():
            setattr(section, k, v)
        section.save()
        return 'updated'


register(ClassesSectionsDataset())
