"""Academic years (sessions such as 2025-26). Natural key: name."""
from academics.models import AcademicYear

from ..registry import Column, Dataset, RowError, register
from ._academic import year_index, year_key


class AcademicYearDataset(Dataset):
    key = 'academic_year'
    label = 'Academic years'
    description = 'The school sessions (for example 2025-26) with start and end dates. Mark exactly one as current.'
    feeds = 'Classes, students, fees, exams, attendance, holidays'
    sheet_name = 'Academic Years'
    order = 10
    natural_key = ('name',)
    module_link = '/admin/academic-years'
    columns = (
        Column('name', 'Academic year', required=True, max_length=100, example='EXAMPLE 2025-26',
               help='Name of the session, for example 2025-26. This is the key: the same name updates that year.'),
        Column('start_date', 'Start date', required=True, type='date', example='2025-04-01',
               help='First day of the session (YYYY-MM-DD).'),
        Column('end_date', 'End date', required=True, type='date', example='2026-03-31',
               help='Last day of the session. Must be after the start date.'),
        Column('is_current', 'Is current', type='bool', example='Yes',
               help='Yes for the session running now. Only one year can be current; leave blank to keep as is.'),
        Column('status', 'Status', type='choice', choices=('planning', 'active', 'completed'), example='active',
               help='planning, active or completed. Blank keeps the existing value (new years start as planning).'),
    )

    def existing_count(self, organization):
        return AcademicYear.all_objects.filter(organization=organization).count()

    def lookup_values(self, organization):
        return {}

    def _existing(self, ctx, row):
        return year_index(ctx).get(year_key(row.values['name']))

    def validate_row(self, ctx, row):
        start, end = row.values.get('start_date'), row.values.get('end_date')
        if start and end:
            if end <= start:
                row.error('end_date', 'The end date must be after the start date.')
            elif (end - start).days > 400:
                row.warn('end_date', 'This session is longer than a year. Please check the dates.')
        if row.values.get('is_current'):
            for other in ctx.sheets.get(self.key, []):
                if other is row:
                    break
                if other.values.get('is_current') and not other.errors:
                    row.error('is_current', f'Only one academic year can be current: row {other.number} is already marked current.')
                    break
        if start and end and not row.errors:
            for y in year_index(ctx).values():
                if y.name.lower() != year_key(row.values['name']) and y.start_date <= end and start <= y.end_date:
                    row.warn('start_date', f'These dates overlap the existing year "{y.name}".')
                    break
            for other in ctx.sheets.get(self.key, []):
                if other is row:
                    break
                if (not other.errors and other.values['name'].lower() != row.values['name'].lower()
                        and other.values['start_date'] <= end and start <= other.values['end_date']):
                    row.warn('start_date', f'These dates overlap row {other.number} of this sheet.')
                    break

    def _fields(self, row, existing):
        fields = {'start_date': row.values['start_date'], 'end_date': row.values['end_date']}
        if row.values.get('status'):
            fields['status'] = row.values['status']
        if row.values.get('is_current') is not None:
            fields['is_current'] = row.values['is_current']
        return fields

    def plan_row(self, ctx, row):
        existing = self._existing(ctx, row)
        if existing is None:
            return 'create'
        changed = {k: v for k, v in self._fields(row, existing).items() if getattr(existing, k) != v}
        return 'update' if changed else 'unchanged'

    def apply_row(self, ctx, row):
        existing = AcademicYear.all_objects.filter(
            organization=ctx.organization, name__iexact=row.values['name']).first()
        fields = self._fields(row, existing)
        if existing is None:
            if row.values.get('is_current') is None:
                fields['is_current'] = False
            AcademicYear(organization=ctx.organization, name=row.values['name'], **fields).save()
            return 'created'
        changed = {k: v for k, v in fields.items() if getattr(existing, k) != v}
        if not changed:
            return 'unchanged'
        for k, v in changed.items():
            setattr(existing, k, v)
        if existing.end_date <= existing.start_date:
            raise RowError('The end date must be after the start date.')
        existing.save()     # AcademicYear.save() demotes every other current year
        return 'updated'


register(AcademicYearDataset())
