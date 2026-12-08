"""Fee structures: the amount of one fee for one class in one academic year (+ billing frequency, due day, late fee).

Natural key: academic year + class + fee name (FeeStructure is unique per year, grade and FeeType).
Only structures are written: no student fee/invoice is ever generated here.

Model limits: a structure applies to a whole class (no section column), has no installments (only a frequency
and one due day), and discount rules (``FeeDiscount``: sibling, merit...) are student-linked concessions in a separate
model: out of scope for this sheet. A FeeType (the fee's name) is created on the fly when it does not exist.
"""
import re
from decimal import Decimal

from academics.models import AcademicYear, Grade
from fees.models import FeeStructure, FeeType
from fees.models_heads import FeeHead

from ..registry import Column, Dataset, RowError, register
from . import _academic as acad

Q = Decimal('0.01')
FREQUENCIES = tuple(k for k, _ in FeeStructure.FREQUENCY_CHOICES)
LATE_TYPES = tuple(k for k, _ in FeeStructure.LATE_FEE_TYPE_CHOICES)


def _q(value):
    return None if value is None else Decimal(value).quantize(Q)


class FeeStructuresDataset(Dataset):
    key = 'fee_structures'
    label = 'Fee structures'
    description = 'What each class pays for each fee in an academic year: amount, frequency, due day and late fee.'
    feeds = 'Student fees and invoices, fee collection, reminders'
    sheet_name = 'Fee Structures'
    order = 75
    depends_on = ('fee_heads',)
    soft_depends_on = ('academic_year', 'classes_sections')
    natural_key = ('academic_year', 'grade', 'fee_name')
    module_link = '/admin/fees/structures'
    columns = (
        Column('academic_year', 'Academic year', lookup='years', example='EXAMPLE 2025-26',
               help='Name of the academic year. Blank means the current year.'),
        Column('grade', 'Class', required=True, lookup='grades', max_length=100, example='Class 5',
               aliases=('class_name', 'standard', 'grade_name'),
               help='Class this fee applies to. Must exist (or be in the Classes and Sections sheet).'),
        Column('fee_name', 'Fee name', max_length=100, example='Tuition Fee', aliases=('fee_type', 'fee'),
               help='Name of the fee (Tuition Fee, Bus Fee...). Blank uses the name of the fee head. Created if new.'),
        Column('fee_head', 'Fee head', lookup='heads', max_length=100, example='TUI', aliases=('head', 'fee_head_code'),
               help='Fee head code or name (see Fee Heads). Blank: guessed from the fee name for new fees.'),
        Column('amount', 'Amount', required=True, type='decimal', min_value=0, max_value=99999999.99, example='12000',
               help='Amount in rupees for one billing period.'),
        Column('frequency', 'Frequency', type='choice', choices=FREQUENCIES, example='yearly',
               choice_aliases={'annual': 'yearly', 'annually': 'yearly', 'once': 'one_time', 'one time': 'one_time',
                               'onetime': 'one_time', 'half yearly': 'half_yearly', 'halfyearly': 'half_yearly',
                               'semester': 'half_yearly', 'term': 'quarterly'},
               help='How often it is billed: ' + ', '.join(FREQUENCIES) + '. Blank keeps the current value (new = yearly).'),
        Column('due_day', 'Due day', type='int', min_value=1, max_value=28, example='10',
               help='Day of the month the fee falls due (1-28). Blank keeps the current value (new = 10).'),
        Column('grace_days', 'Grace days', type='int', min_value=0, max_value=365, example='5',
               help='Days after the due date before a late fee starts.'),
        Column('late_fee_type', 'Late fee type', type='choice', choices=LATE_TYPES, example='none',
               choice_aliases={'daily': 'daily_fixed', 'per day': 'daily_fixed', 'fixed': 'one_time_fixed',
                               'one time': 'one_time_fixed', 'percentage': 'percentage_per_month',
                               'percent': 'percentage_per_month'},
               help='none, daily_fixed (amount per day), one_time_fixed (flat amount) or percentage_per_month.'),
        Column('late_fee_value', 'Late fee value', type='decimal', min_value=0, max_value=99999999.99, example='',
               aliases=('late_fee_per_day', 'late_fee'),
               help='Amount per day, flat amount, or percent per month (max 100), depending on the late fee type.'),
        Column('max_late_fee', 'Maximum late fee', type='decimal', min_value=0, max_value=99999999.99, example='',
               help='Optional cap on the late fee. Blank keeps the current value.'),
        Column('is_refundable', 'Refundable', type='bool', example='No', help='Yes for refundable deposits.'),
        Column('description', 'Description', example='', help='Optional note.'),
        Column('is_active', 'Active', type='bool', example='Yes', help='Blank keeps the existing value (new = Yes).'),
    )

    # ------------------------------------------------------------------ lookups
    def existing_count(self, organization):
        return FeeStructure.objects.filter(academic_year__organization=organization).count()

    def lookup_values(self, organization):
        years = AcademicYear.all_objects.filter(organization=organization).values_list('name', flat=True)
        grades = Grade.objects.filter(academic_year__organization=organization).values_list('name', flat=True).distinct()
        heads = FeeHead.all_objects.filter(organization=organization, is_active=True).values_list('code', flat=True)
        return {'years': list(years), 'grades': list(grades), 'heads': list(heads)}

    # ------------------------------------------------------------------ resolution
    def _year_name(self, ctx, row):
        text = row.values.get('academic_year')
        if text:
            if acad.sheet_year(ctx, text) is not None or acad.year_key(text) in acad.year_index(ctx):
                return text, None
            return None, f'Academic year "{text}" was not found. Add it in the Academic Years sheet or fix the name.'
        current = acad.sheet_current_year(ctx)
        if current is not None:
            return current.values['name'], None
        db = acad.current_year(ctx)
        if db is not None:
            return db.name, None
        return None, 'No academic year is set up yet. Add one in the Academic Years sheet first.'

    def _db_head(self, ctx, text):
        text = text.strip()
        return (FeeHead.all_objects.filter(organization=ctx.organization, code__iexact=text).first()
                or FeeHead.all_objects.filter(organization=ctx.organization, name__iexact=text).first())

    def _head_known(self, ctx, text):
        """-> (display name of the head, or None) from the workbook's fee_heads rows or the database."""
        low = text.strip().lower()
        for r in ctx.rows('fee_heads'):
            if (r.values.get('row_type') or 'head') != 'head':
                continue
            if (r.values.get('code') or '').strip().lower() == low or (r.values.get('name') or '').strip().lower() == low:
                return r.values.get('name') or r.values.get('code')
        head = self._db_head(ctx, text)
        return head.name if head else None

    def _grade_known(self, ctx, year_name, text):
        year = acad.year_index(ctx).get(acad.year_key(year_name))
        if year is not None and acad.find_grade(ctx.organization, year, text) is not None:
            return True
        key = acad.grade_key(text)
        for r in ctx.rows('classes_sections'):
            if (acad.year_key(r.scratch.get('year_name')) == acad.year_key(year_name)
                    and acad.grade_key(r.values['grade']) == key):
                return True
        return False

    def _fee_name(self, row, head_name=None):
        return (row.values.get('fee_name') or head_name or '').strip()

    def natural_key_of(self, ctx, row):
        name, _ = self._year_name(ctx, row)
        fee = self._fee_name(row, row.values.get('fee_head'))
        if not name or not fee:
            return None
        return (acad.year_key(name), acad.grade_key(row.values['grade']), fee.lower())

    # ------------------------------------------------------------------ validation
    def validate_row(self, ctx, row):
        v = row.values
        name, err = self._year_name(ctx, row)
        if err:
            row.error('academic_year', err)
            return
        row.scratch['year_name'] = name
        if not self._grade_known(ctx, name, v['grade']):
            row.error('grade', f'Class "{v["grade"]}" was not found in {name}. Add it in the Classes and Sections '
                               'sheet or fix the name.')
        head_name = None
        if v.get('fee_head'):
            head_name = self._head_known(ctx, v['fee_head'])
            if head_name is None:
                row.error('fee_head', f'Fee head "{v["fee_head"]}" was not found. Add it in the Fee Heads sheet or fix the name.')
        fee = self._fee_name(row, head_name)
        if not fee:
            row.error('fee_name', 'Give a Fee name, or a Fee head to take the name from.')
            return
        if len(fee) > 100:
            row.error('fee_name', 'Too long (maximum 100 characters).')
        row.scratch['fee_name'] = fee
        late_type, value = v.get('late_fee_type'), v.get('late_fee_value')
        if late_type == 'percentage_per_month' and value is not None and value > 100:
            row.error('late_fee_value', 'A percentage cannot exceed 100.')
        if late_type not in (None, 'none') and (value is None or value <= 0):
            existing = self._structure(ctx, row)
            if value is not None or existing is None or existing.late_fee_per_day <= 0:
                row.error('late_fee_value', 'Late fee value must be greater than 0 for this late fee type.')
        if late_type == 'none' and value:
            row.warn('late_fee_value', 'The late fee type is none, so the late fee value is ignored.')
        if v.get('amount') is not None and v['amount'] == 0:
            row.warn('amount', 'The amount is 0.')

    # ------------------------------------------------------------------ database objects
    def _structure(self, ctx, row):
        year = AcademicYear.all_objects.filter(organization=ctx.organization,
                                               name__iexact=row.scratch['year_name']).first()
        if year is None:
            return None
        grade = acad.find_grade(ctx.organization, year, row.values['grade'])
        if grade is None:
            return None
        fee_type = self._fee_type(ctx, row)
        if fee_type is None:
            return None
        return FeeStructure.objects.filter(academic_year=year, grade=grade, fee_type=fee_type).first()

    def _fee_type(self, ctx, row):
        name = row.scratch['fee_name']
        qs = FeeType.all_objects.filter(organization=ctx.organization)
        return qs.filter(name__iexact=name).first() or qs.filter(code__iexact=name).first()

    def _fields(self, ctx, row):
        v = row.values
        fields = {'amount': _q(v['amount'])}
        for c in ('frequency', 'due_day', 'grace_days', 'late_fee_type', 'is_refundable', 'description', 'is_active'):
            if v.get(c) is not None:
                fields[c] = v[c]
        if v.get('late_fee_value') is not None:
            fields['late_fee_per_day'] = _q(v['late_fee_value'])
        if v.get('max_late_fee') is not None:
            fields['max_late_fee'] = _q(v['max_late_fee'])
        if v.get('fee_head'):
            head = self._db_head(ctx, v['fee_head'])
            if head is not None:
                fields['fee_head'] = head
        return fields

    # ------------------------------------------------------------------ plan / apply
    def plan_row(self, ctx, row):
        obj = self._structure(ctx, row)
        if obj is None:
            return 'create'
        fields = self._fields(ctx, row)
        return 'update' if any(getattr(obj, k) != val for k, val in fields.items()) else 'unchanged'

    def _new_code(self, ctx, name):
        base = (re.sub(r'[^A-Z0-9]+', '', name.upper()) or 'FEE')[:20]
        code, n = base, 1
        while FeeType.all_objects.filter(organization=ctx.organization, code__iexact=code).exists():
            n += 1
            code = f'{base[:20 - len(str(n))]}{n}'
        return code

    def apply_row(self, ctx, row):
        year = AcademicYear.all_objects.filter(organization=ctx.organization,
                                               name__iexact=row.scratch['year_name']).first()
        if year is None:
            raise RowError(f'Academic year "{row.scratch["year_name"]}" does not exist (its row may have failed).')
        grade = acad.find_grade(ctx.organization, year, row.values['grade'])
        if grade is None:
            raise RowError(f'Class "{row.values["grade"]}" does not exist in {year.name} (its row may have failed).')
        if row.values.get('fee_head') and self._db_head(ctx, row.values['fee_head']) is None:
            raise RowError(f'Fee head "{row.values["fee_head"]}" does not exist (its row may have failed).')
        fields = self._fields(ctx, row)
        fee_type = self._fee_type(ctx, row)
        if fee_type is None:
            freq = fields.get('frequency', 'yearly')
            fee_type = FeeType.all_objects.create(
                organization=ctx.organization, name=row.scratch['fee_name'],
                code=self._new_code(ctx, row.scratch['fee_name']), frequency=freq if freq != 'half_yearly' else 'yearly',
                is_recurring=freq != 'one_time')
        obj = FeeStructure.objects.filter(academic_year=year, grade=grade, fee_type=fee_type).first()
        if obj is None:
            FeeStructure.objects.create(academic_year=year, grade=grade, fee_type=fee_type, **fields)
            return 'created'
        changed = {k: val for k, val in fields.items() if getattr(obj, k) != val}
        if not changed:
            return 'unchanged'
        for k, val in changed.items():
            setattr(obj, k, val)
        obj.save()
        return 'updated'


register(FeeStructuresDataset())
