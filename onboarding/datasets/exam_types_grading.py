"""Exam types, grading scales (with their grade bands) and the report-card settings, on ONE sheet.

A `kind` column says what a row is:

* ``exam_type``     -> ExamType (unique per school by code; the code is derived from the name when blank)
* ``grading_scale`` -> one GradeRange band of a GradingScale (scale = the ``name`` column, grade = the label).
                       This is the scale that marks, grades and report cards read (``is_default`` picks the active one).
* ``setting``       -> a SchoolSettings field (report card board / language); ``name`` is the setting, ``value`` its value.

Model limits: ExamType has no pass marks (``Exam.passing_marks`` is set per exam) and SchoolSettings has no pass
percentage or rounding rule, so neither exists here. ``GradingSystem`` (a second, parallel grade table used first by
ExamResult) is deliberately not imported: the admin screen for exams configures GradingScale/GradeRange.
"""
import re
from decimal import Decimal

from academics.models import ExamType, GradeRange, GradingScale, SchoolSettings

from ..registry import Column, Dataset, RowError, register

KINDS = ('exam_type', 'grading_scale', 'setting')
Q = Decimal('0.01')
GAP_TOLERANCE = Decimal('1.00')     # 89 -> 90 and 89.99 -> 90 are fine; a bigger hole is warned about

SETTINGS = {
    'report_card_board': ('Report card board', ('generic', 'cbse', 'icse', 'state'),
                          {'general': 'generic', 'default': 'generic', 'state board': 'state', 'state_board': 'state'}),
    'report_card_language': ('Report card language', ('en', 'en_hi'),
                             {'english': 'en', 'english + hindi': 'en_hi', 'english and hindi': 'en_hi',
                              'hindi': 'en_hi', 'en+hi': 'en_hi', 'en-hi': 'en_hi'}),
}
SETTING_ALIASES = {'board': 'report_card_board', 'report card board': 'report_card_board',
                   'language': 'report_card_language', 'report card language': 'report_card_language'}


def _q(value):
    return None if value is None else Decimal(value).quantize(Q)


def derive_code(name):
    code = re.sub(r'[^A-Z0-9]+', '', (name or '').upper())
    return (code or 'EXAM')[:20]


def setting_key(text):
    t = re.sub(r'\s+', ' ', (text or '').strip().lower().replace('_', ' '))
    for key in SETTINGS:
        if t == key.replace('_', ' '):
            return key
    return SETTING_ALIASES.get(t)


class ExamTypesGradingDataset(Dataset):
    key = 'exam_types_grading'
    label = 'Exam types and grading'
    description = ('Exam types (Unit Test, Half Yearly...), grading scales with their grade bands, and the report card '
                   'settings. One row per exam type, per grade band, or per setting.')
    feeds = 'Exams and marks, grades, report cards'
    sheet_name = 'Exam Types and Grading'
    order = 60
    natural_key = ('kind', 'name', 'grade')
    module_link = '/admin/exams'
    columns = (
        Column('kind', 'Kind', required=True, type='choice', choices=KINDS, example='exam_type',
               choice_aliases={'exam': 'exam_type', 'examtype': 'exam_type', 'exam type': 'exam_type',
                               'grading': 'grading_scale', 'scale': 'grading_scale', 'grade': 'grading_scale',
                               'grade_band': 'grading_scale', 'band': 'grading_scale', 'settings': 'setting'},
               help='exam_type = an exam type; grading_scale = one grade band of a grading scale; '
                    'setting = a report card setting.'),
        Column('name', 'Name', required=True, max_length=100, example='EXAMPLE Half Yearly',
               help='Exam type name, OR grading scale name (repeat it on every band row), OR the setting '
                    '(report_card_board / report_card_language).'),
        Column('code', 'Exam code', max_length=20, example='EXAMPLE-HY', aliases=('exam_code',),
               help='Exam types only. Short unique code (UT1, HY). Blank derives it from the name. The same code updates that exam type.'),
        Column('max_marks', 'Default max marks', type='decimal', min_value=0, max_value=999.99, example='100',
               aliases=('default_max_marks', 'maximum_marks'),
               help='Exam types only. Default maximum marks (blank keeps the current value; new = 100).'),
        Column('weightage', 'Weightage', type='decimal', min_value=0, max_value=999.99, example='1',
               help='Exam types only. Weightage for the final grade calculation (blank keeps the current value; new = 1).'),
        Column('display_order', 'Order', type='int', min_value=0, max_value=100000, example='1',
               help='Exam types only. Position in lists (smaller first).'),
        Column('is_active', 'Active', type='bool', example='Yes',
               help='Exam types and grading scales. Yes or No. Blank keeps the existing value (new = Yes).'),
        Column('description', 'Description', example='', help='Optional note for the exam type or grading scale.'),
        Column('grade', 'Grade', max_length=5, example='A+', aliases=('grade_label',),
               help='Grading scale rows only. The grade label of the band (A+, A, B...), up to 5 characters.'),
        Column('min_percentage', 'From %', type='decimal', min_value=0, max_value=100, example='90',
               aliases=('min_percent', 'min', 'from'), help='Grading scale rows only. Lowest percentage of the band (0-100).'),
        Column('max_percentage', 'To %', type='decimal', min_value=0, max_value=100, example='100',
               aliases=('max_percent', 'max', 'to'), help='Grading scale rows only. Highest percentage of the band (0-100).'),
        Column('grade_point', 'Grade point', type='decimal', min_value=0, max_value=9.99, example='9',
               help='Grading scale rows only. Optional grade point (0-9.99).'),
        Column('remark', 'Remark', max_length=100, example='Outstanding', aliases=('band_description',),
               help='Grading scale rows only. Optional remark such as Excellent.'),
        Column('is_default', 'Default scale', type='bool', example='Yes',
               help='Grading scale rows only. Yes makes this the scale used for marks and report cards (any row of the scale).'),
        Column('value', 'Value', max_length=50, example='cbse', aliases=('setting_value',),
               help='Setting rows only. report_card_board: generic, cbse, icse or state. report_card_language: en or en_hi.'),
    )

    # ------------------------------------------------------------------ helpers
    def existing_count(self, organization):
        return (ExamType.all_objects.filter(organization=organization).count()
                + GradingScale.all_objects.filter(organization=organization).count())

    def lookup_values(self, organization):
        return {}

    def _code(self, row):
        return (row.values.get('code') or derive_code(row.values['name'])).upper()

    def natural_key_of(self, ctx, row):
        kind, name = row.values['kind'], row.values['name'].strip().lower()
        if kind == 'exam_type':
            return (kind, self._code(row).lower())
        if kind == 'grading_scale':
            return (kind, name, (row.values.get('grade') or '').lower())
        return (kind, setting_key(name) or name)

    def prepare(self, ctx):
        """Index the raw rows of the sheet: which (scale, grade) pairs the file sets and which row ends each scale."""
        overridden, last_row = set(), {}
        for r in ctx.sheets.get(self.key, []):
            if (r.raw.get('kind') or '').strip().lower() in ('grading_scale', 'grading', 'scale', 'grade', 'grade_band', 'band'):
                scale = (r.raw.get('name') or '').strip().lower()
                overridden.add((scale, (r.raw.get('grade') or '').strip().lower()))
                last_row[scale] = r.number
        ctx.memo('egr_overridden', lambda: overridden)
        ctx.memo('egr_last_row', lambda: last_row)
        ctx.memo('egr_bands', dict)     # scale -> [(min, max, grade, row number)] of valid file rows

    # ------------------------------------------------------------------ validation
    def validate_row(self, ctx, row):
        kind = row.values['kind']
        irrelevant = {
            'exam_type': ('grade', 'min_percentage', 'max_percentage', 'grade_point', 'remark', 'is_default', 'value'),
            'grading_scale': ('code', 'max_marks', 'weightage', 'display_order', 'value'),
            'setting': ('code', 'max_marks', 'weightage', 'display_order', 'is_active', 'description', 'grade',
                        'min_percentage', 'max_percentage', 'grade_point', 'remark', 'is_default'),
        }[kind]
        if any(row.raw.get(c) for c in irrelevant):
            row.warn('kind', 'Some cells are not used for this kind of row and were ignored.')
        getattr(self, f'_validate_{kind}')(ctx, row)

    def _validate_exam_type(self, ctx, row):
        v = row.values
        if v.get('max_marks') is not None and v['max_marks'] <= 0:
            row.error('max_marks', 'Maximum marks must be greater than 0.')
        row.scratch['code'] = self._code(row)
        existing = self._exam_type(ctx, row)
        if existing is None and ExamType.all_objects.filter(
                organization=ctx.organization, code__iexact=row.scratch['code']).exists():
            row.error('code', 'This code is already used by another exam type.')   # defensive; _exam_type matches by code

    def _validate_setting(self, ctx, row):
        key = setting_key(row.values['name'])
        if key is None:
            row.error('name', 'Unknown setting. Use report_card_board or report_card_language.')
            return
        _, choices, aliases = SETTINGS[key]
        value = (row.values.get('value') or '').strip().lower()
        if not value:
            row.error('value', 'Value is required for a setting row.')
            return
        value = aliases.get(value, value)
        if value not in choices:
            row.error('value', 'Choose one of: ' + ', '.join(choices) + '.')
            return
        row.scratch['setting'] = (key, value)

    def _validate_grading_scale(self, ctx, row):
        v = row.values
        for c, label in (('grade', 'Grade'), ('min_percentage', 'From %'), ('max_percentage', 'To %')):
            if v.get(c) is None:
                row.error(c, f'{label} is required for a grading scale row.')
        if row.errors:
            return
        lo, hi = _q(v['min_percentage']), _q(v['max_percentage'])
        if lo > hi:
            row.error('min_percentage', 'From % cannot be higher than To %.')
            return
        scale_key = v['name'].strip().lower()
        file_bands = ctx.memo('egr_bands', dict).setdefault(scale_key, [])
        for b_lo, b_hi, b_grade, b_row in [*file_bands, *self._db_bands(ctx, scale_key)]:
            if lo < b_hi and b_lo < hi:     # share more than a single point
                src = f'row {b_row}' if b_row else 'the grade already saved'
                row.error('min_percentage', f'Overlaps grade {b_grade} ({b_lo}-{b_hi}%) from {src}. '
                                            'Grade bands must not overlap.')
                return
        touching = [b for b in [*file_bands, *self._db_bands(ctx, scale_key)] if lo == b[1] or hi == b[0]]
        if touching:
            row.warn('min_percentage', f'Shares the boundary {lo if lo == touching[0][1] else hi}% with grade '
                                       f'{touching[0][2]}. That exact percentage gets the higher grade.')
        file_bands.append((lo, hi, v['grade'], row.number))
        if ctx.memo('egr_last_row', dict).get(scale_key) == row.number:
            self._coverage_warning(ctx, row, [*file_bands, *self._db_bands(ctx, scale_key)])

    def _db_bands(self, ctx, scale_key):
        """Bands saved in the database for the scale that this file does not (re)set."""
        def build():
            index = {}
            overridden = ctx.memo('egr_overridden', set)
            for scale in GradingScale.all_objects.filter(organization=ctx.organization):
                for rng in scale.ranges.all():
                    if (scale.name.strip().lower(), rng.grade.lower()) in overridden:
                        continue
                    index.setdefault(scale.name.strip().lower(), []).append(
                        (_q(rng.min_percentage), _q(rng.max_percentage), rng.grade, None))
            return index
        return ctx.memo('egr_db_bands', build).get(scale_key, [])

    def _coverage_warning(self, ctx, row, bands):
        bands = sorted(bands, key=lambda b: (b[0], b[1]))
        problems = []
        if bands[0][0] > GAP_TOLERANCE:
            problems.append(f'nothing covers 0-{bands[0][0]}%')
        reach = bands[0][1]
        for lo, hi, _, _ in bands[1:]:
            if lo - reach > GAP_TOLERANCE:
                problems.append(f'nothing covers {reach}-{lo}%')
            reach = max(reach, hi)
        if reach < Decimal(100) - GAP_TOLERANCE:
            problems.append(f'nothing covers {reach}-100%')
        if problems:
            row.warn('min_percentage', 'Grade bands of this scale leave gaps: ' + '; '.join(problems)
                     + '. Students with those percentages would get no grade.')

    # ------------------------------------------------------------------ lookups of existing rows
    def _exam_type(self, ctx, row):
        code = row.scratch.get('code') or self._code(row)
        found = ExamType.all_objects.filter(organization=ctx.organization, code__iexact=code).first()
        if found is None and not row.values.get('code'):
            found = ExamType.all_objects.filter(organization=ctx.organization, name__iexact=row.values['name']).first()
        return found

    def _scale(self, ctx, row):
        return GradingScale.all_objects.filter(organization=ctx.organization,
                                               name__iexact=row.values['name'].strip()).order_by('created_at').first()

    # ------------------------------------------------------------------ exam type
    def _exam_fields(self, row):
        v = row.values
        fields = {}
        for col, field in (('max_marks', 'default_max_marks'), ('weightage', 'weightage')):
            if v.get(col) is not None:
                fields[field] = _q(v[col])
        for col in ('display_order', 'is_active', 'description'):
            if v.get(col) is not None:
                fields[col] = v[col]
        return fields

    def _plan_exam_type(self, ctx, row):
        obj = self._exam_type(ctx, row)
        if obj is None:
            return 'create'
        fields = self._exam_fields(row)
        if obj.name != row.values['name'] and not row.values.get('code'):
            pass    # matched by name: keep the name
        elif obj.name != row.values['name']:
            fields['name'] = row.values['name']
        return 'update' if any(getattr(obj, k) != v for k, v in fields.items()) else 'unchanged'

    def _apply_exam_type(self, ctx, row):
        obj = self._exam_type(ctx, row)
        fields = self._exam_fields(row)
        if obj is None:
            code = row.scratch['code']
            ExamType.all_objects.create(organization=ctx.organization, name=row.values['name'], code=code, **fields)
            return 'created'
        if row.values.get('code') and obj.name != row.values['name']:
            fields['name'] = row.values['name']
        changed = {k: v for k, v in fields.items() if getattr(obj, k) != v}
        if not changed:
            return 'unchanged'
        for k, v in changed.items():
            setattr(obj, k, v)
        obj.save()
        return 'updated'

    # ------------------------------------------------------------------ grading band
    def _band_fields(self, row):
        v = row.values
        fields = {'min_percentage': _q(v['min_percentage']), 'max_percentage': _q(v['max_percentage'])}
        if v.get('grade_point') is not None:
            fields['grade_point'] = _q(v['grade_point'])
        if v.get('remark') is not None:
            fields['description'] = v['remark']
        return fields

    def _plan_grading_scale(self, ctx, row):
        scale = self._scale(ctx, row)
        if scale is None:
            return 'create'
        rng = scale.ranges.filter(grade__iexact=row.values['grade']).first()
        if rng is None:
            return 'create'
        changed = any(getattr(rng, k) != v for k, v in self._band_fields(row).items())
        return 'update' if changed or self._scale_changes(scale, row) else 'unchanged'

    def _scale_changes(self, scale, row):
        changes = {}
        if row.values.get('is_active') is not None and scale.is_active != row.values['is_active']:
            changes['is_active'] = row.values['is_active']
        if row.values.get('is_default') is not None and scale.is_default != row.values['is_default']:
            changes['is_default'] = row.values['is_default']
        if row.values.get('description') is not None and scale.description != row.values['description']:
            changes['description'] = row.values['description']
        return changes

    def _apply_grading_scale(self, ctx, row):
        outcome = 'unchanged'
        scale = self._scale(ctx, row)
        if scale is None:
            scale = GradingScale(organization=ctx.organization, name=row.values['name'].strip(),
                                 description=row.values.get('description') or '',
                                 is_default=bool(row.values.get('is_default')),
                                 is_active=True if row.values.get('is_active') is None else row.values['is_active'])
            scale.save()
            outcome = 'created'
        else:
            changes = self._scale_changes(scale, row)
            if changes:
                for k, val in changes.items():
                    setattr(scale, k, val)
                scale.save()
                outcome = 'updated'
        rng = scale.ranges.filter(grade__iexact=row.values['grade']).first()
        fields = self._band_fields(row)
        if rng is None:
            GradeRange.objects.create(grading_scale=scale, grade=row.values['grade'], **fields)
            return 'created' if outcome == 'created' else 'updated'
        changed = {k: v for k, v in fields.items() if getattr(rng, k) != v}
        if changed:
            for k, v in changed.items():
                setattr(rng, k, v)
            rng.save()
            return 'updated' if outcome != 'created' else 'created'
        return outcome

    # ------------------------------------------------------------------ setting
    def _plan_setting(self, ctx, row):
        key, value = row.scratch['setting']
        obj = SchoolSettings.all_objects.filter(organization=ctx.organization).first()
        return 'create' if obj is None else ('unchanged' if getattr(obj, key) == value else 'update')

    def _apply_setting(self, ctx, row):
        key, value = row.scratch['setting']
        obj = SchoolSettings.all_objects.filter(organization=ctx.organization).first()
        if obj is None:
            SchoolSettings.all_objects.create(organization=ctx.organization, **{key: value})
            return 'created'
        if getattr(obj, key) == value:
            return 'unchanged'
        setattr(obj, key, value)
        obj.save(update_fields=[key, 'updated_at'])
        return 'updated'

    # ------------------------------------------------------------------ contract
    def plan_row(self, ctx, row):
        return getattr(self, f'_plan_{row.values["kind"]}')(ctx, row)

    def apply_row(self, ctx, row):
        return getattr(self, f'_apply_{row.values["kind"]}')(ctx, row)


register(ExamTypesGradingDataset())
