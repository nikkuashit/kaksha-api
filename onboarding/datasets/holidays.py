"""Holidays and vacations. Natural key: date + name. A start/end range creates one holiday per day.

The Holiday model has name, date, type (national/religious/school/vacation), is_optional, description and
applicable departments (empty = everyone). It has no academic year and no students/staff switch; the academic year
column is only used to sanity-check the dates.
"""
from datetime import timedelta

from hr.models import Department, Holiday

from ..registry import Column, Dataset, RowError, register
from . import _academic as acad

MAX_RANGE_DAYS = 62


def _split(text):
    return [p.strip() for p in (text or '').replace(';', ',').split(',') if p.strip()]


class HolidaysDataset(Dataset):
    key = 'holidays'
    label = 'Holidays'
    description = 'School holidays and vacations. Give an end date to cover several days in one row.'
    feeds = 'Attendance, leave calculation, calendar, timetable'
    sheet_name = 'Holidays'
    order = 80
    soft_depends_on = ('academic_year', 'departments_designations')
    natural_key = ('date', 'name')
    module_link = '/admin/holidays'
    columns = (
        Column('name', 'Holiday name', required=True, max_length=100, example='EXAMPLE Diwali', help='Name of the holiday.'),
        Column('date', 'Date', required=True, type='date', example='2025-10-20',
               aliases=('start_date', 'from_date'), help='The holiday date, or the first day of a range (YYYY-MM-DD).'),
        Column('end_date', 'End date', type='date', example='2025-10-24', aliases=('to_date',),
               help='Optional. Last day of a range; one holiday is created per day (up to 62 days).'),
        Column('holiday_type', 'Type', type='choice', choices=('national', 'religious', 'school', 'vacation'),
               choice_aliases={'public': 'national', 'optional': 'national', 'festival': 'religious',
                               'holiday': 'national'},
               example='religious', aliases=('type',),
               help='national (public), religious, school or vacation. Blank means national for new holidays. '
                    '"optional" means a national holiday that staff may choose to take.'),
        Column('is_optional', 'Optional holiday', type='bool', example='No',
               help='Yes if staff may choose to work on this day (restricted holiday).'),
        Column('departments', 'Applies to departments', max_length=500, example='',
               help='Optional. Department names separated by commas. Blank means everyone.'),
        Column('academic_year', 'Academic year', lookup='years', example='',
               help='Optional. Only used to warn you when the date falls outside that year.'),
        Column('description', 'Description', example='', help='Optional note.'),
    )

    def existing_count(self, organization):
        return Holiday.all_objects.filter(organization=organization).count()

    def lookup_values(self, organization):
        from academics.models import AcademicYear
        years = AcademicYear.all_objects.filter(organization=organization).values_list('name', flat=True)
        return {'years': list(years)}

    def _departments(self, ctx):
        return ctx.memo('departments', lambda: {
            d.name.lower(): d for d in Department.all_objects.filter(organization=ctx.organization)})

    def _dates(self, row):
        start, end = row.values['date'], row.values.get('end_date') or row.values['date']
        return [start + timedelta(days=i) for i in range((end - start).days + 1)]

    def natural_key_of(self, ctx, row):
        return None     # a range spans many keys: duplicates are checked in validate_row

    def validate_row(self, ctx, row):
        start, end = row.values['date'], row.values.get('end_date')
        if end is not None:
            if end < start:
                row.error('end_date', 'The end date cannot be before the start date.')
                return
            if (end - start).days + 1 > MAX_RANGE_DAYS:
                row.error('end_date', f'A range can cover at most {MAX_RANGE_DAYS} days. Split it into several rows.')
                return
        name_key = row.values['name'].lower()
        seen = ctx.memo('holiday_seen', dict)
        for day in self._dates(row):
            first = seen.get((day, name_key))
            if first is not None:
                row.error('date', f'"{row.values["name"]}" on {day.isoformat()} is already listed in row {first}. '
                                  'The later row was not imported.')
                return
        for day in self._dates(row):
            seen[(day, name_key)] = row.number

        row.scratch['departments'] = []     # Department objects that already exist
        row.scratch['pending_departments'] = []     # names that only exist in this workbook (created earlier in the run)
        sheet_names = {r.values['name'].lower(): r.values['name'] for r in ctx.rows('departments_designations')
                       if r.values.get('type') == 'department'}
        for dept in _split(row.values.get('departments')):
            found = self._departments(ctx).get(dept.lower())
            if found is not None:
                row.scratch['departments'].append(found)
            elif dept.lower() in sheet_names:
                row.scratch['pending_departments'].append(sheet_names[dept.lower()])
            else:
                row.error('departments', f'Department "{dept}" was not found. Add it first or fix the name.')

        year_name = row.values.get('academic_year')
        if year_name:
            sheet_row = acad.sheet_year(ctx, year_name)
            db_year = acad.year_index(ctx).get(acad.year_key(year_name))
            if sheet_row is not None:
                s, e = sheet_row.values['start_date'], sheet_row.values['end_date']
            elif db_year is not None:
                s, e = db_year.start_date, db_year.end_date
            else:
                row.error('academic_year', f'Academic year "{year_name}" was not found.')
                return
            if start < s or (end or start) > e:
                row.warn('date', f'The date is outside the academic year {year_name} ({s} to {e}).')
        if row.raw.get('holiday_type', '').strip().lower() == 'optional' and row.values.get('is_optional') is None:
            row.values['is_optional'] = True

    def _fields(self, row):
        fields = {}
        if row.values.get('holiday_type'):
            fields['holiday_type'] = row.values['holiday_type']
        if row.values.get('is_optional') is not None:
            fields['is_optional'] = row.values['is_optional']
        if row.values.get('description') is not None:
            fields['description'] = row.values['description']
        return fields

    def _existing(self, ctx, day, row):
        return Holiday.all_objects.filter(organization=ctx.organization, date=day,
                                          name__iexact=row.values['name']).first()

    def _apply_departments(self, ctx, row):
        """Department objects for the row at apply time: those found at validation plus the ones this workbook
        created earlier in the run (looked up fresh in the database)."""
        depts = list(row.scratch['departments'])
        for name in row.scratch.get('pending_departments', []):
            found = Department.all_objects.filter(organization=ctx.organization, name__iexact=name).first()
            if found is None:
                raise RowError(f'Department "{name}" could not be created (see its row in the Departments sheet).')
            depts.append(found)
        return depts

    def plan_row(self, ctx, row):
        outcomes = set()
        for day in self._dates(row):
            h = self._existing(ctx, day, row)
            if h is None:
                outcomes.add('create')
                continue
            changed = any(getattr(h, k) != v for k, v in self._fields(row).items())
            if row.scratch.get('pending_departments'):
                changed = True      # the department does not exist yet, so the link cannot already be there
            elif row.scratch['departments']:
                changed = changed or set(h.applicable_departments.values_list('pk', flat=True)) != {d.pk for d in row.scratch['departments']}
            outcomes.add('update' if changed else 'unchanged')
        return 'create' if 'create' in outcomes else ('update' if 'update' in outcomes else 'unchanged')

    def apply_row(self, ctx, row):
        depts = self._apply_departments(ctx, row)
        outcomes = set()
        for day in self._dates(row):
            h = self._existing(ctx, day, row)
            fields = self._fields(row)
            if h is None:
                h = Holiday(organization=ctx.organization, name=row.values['name'], date=day,
                            **{'holiday_type': 'national', **fields})
                h.save()
                if depts:
                    h.applicable_departments.set(depts)
                outcomes.add('created')
                continue
            changed = False
            for k, v in fields.items():
                if getattr(h, k) != v:
                    setattr(h, k, v)
                    changed = True
            if changed:
                h.save()
            if depts and set(h.applicable_departments.values_list('pk', flat=True)) != {d.pk for d in depts}:
                h.applicable_departments.set(depts)
                changed = True
            outcomes.add('updated' if changed else 'unchanged')
        return 'created' if 'created' in outcomes else ('updated' if 'updated' in outcomes else 'unchanged')


register(HolidaysDataset())
