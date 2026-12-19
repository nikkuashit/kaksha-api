"""Students (with their first parent), one row per student. Natural key: admission number.

This sheet does not re-implement the student import: it drives ``academics.student_import`` (validation rules,
parent matching by phone/e-mail, login creation, the normal ``Student`` create path that auto-issues the ID card,
duplicate-student warnings). What it adds is the framework contract (create / update / unchanged, per-row atomicity)
and class resolution against the SAME workbook (``classes_sections``) as well as the database.
"""
import re
from types import SimpleNamespace

from academics import student_import as si
from academics.models import AcademicYear, Grade, Section, Student, StudentParent

from ..registry import Column, Dataset, RowError, register
from . import _academic as acad
from . import _people as people

ALIAS_FOR = {}
for _alias, _col in si.ALIASES.items():
    ALIAS_FOR.setdefault(_col, []).append(_alias)

LABELS = {
    'first_name': 'First name', 'last_name': 'Last name', 'admission_number': 'Admission number',
    'date_of_birth': 'Date of birth', 'gender': 'Gender', 'academic_year': 'Academic year', 'grade': 'Class',
    'section': 'Section', 'roll_number': 'Roll number', 'father_name': 'Father name', 'mother_name': 'Mother name',
    'guardian_name': 'Guardian name', 'parent_phone': 'Parent phone', 'parent_email': 'Parent email',
    'address': 'Address', 'blood_group': 'Blood group', 'admission_date': 'Admission date',
    'messaging_consent': 'Consent for WhatsApp/SMS (Yes/No)',
    'rte': 'RTE admission (Yes/No)', 'rte_reference_no': 'RTE reference number', 'social_category': 'Social category',
}
_LABEL_RE = re.compile(r'\b(' + '|'.join(re.escape(k) for k in LABELS) + r')\b')
_NUMBER_COLUMNS = ('admission_number', 'roll_number', 'parent_phone')
_ALREADY_EXISTS = 'Already exists'


def _plain(message):
    """student_import messages name fields like parent_phone: show the column label instead."""
    text = _LABEL_RE.sub(lambda m: LABELS[m.group(1)], message)
    return text[:1].upper() + text[1:]


def _col(name, **kw):
    kw.setdefault('aliases', tuple(ALIAS_FOR.get(name, ())))
    return Column(name, LABELS[name], **kw)


class PlannedSection:
    """A section that is defined in this workbook (classes_sections sheet) and does not exist in the database yet."""

    def __init__(self, year_name, grade_name, name, number):
        self.id = ('planned', acad.year_key(year_name), si.norm_grade(grade_name), name.strip().lower())
        self.name = name
        self.grade = SimpleNamespace(name=grade_name, number=number)
        self.academic_year = SimpleNamespace(name=year_name)
        self.grade_id = None


def _keys(grade_name, number):
    keys = [si.norm_grade(grade_name)]
    if number and number > 0:
        keys.append(str(number))
    return keys


class StudentsDataset(Dataset):
    key = 'students'
    label = 'Students'
    description = ('One row per student with the first parent (father, else mother, else guardian). '
                   'Parent logins are created from the phone number; more guardians go in the Parents sheet.')
    feeds = 'Attendance, fees, exams and report cards, ID cards, parent portal'
    sheet_name = 'Students'
    order = 40
    depends_on = ('classes_sections',)
    natural_key = ('admission_number',)
    module_link = '/admin/students'
    columns = (
        _col('first_name', required=True, max_length=100, example='Aarav', help='Student first name.'),
        _col('last_name', required=True, max_length=100, example='Sharma', help='Student last name.'),
        _col('admission_number', required=True, max_length=50, example='EXAMPLE-001',
             help='Unique per school. The same number updates that student. Format the column as Text to keep leading zeros.'),
        _col('date_of_birth', required=True, example='2015-06-15', help='YYYY-MM-DD or DD/MM/YYYY.'),
        _col('gender', required=True, lookup='genders', example='male', help='male, female or other.'),
        _col('academic_year', lookup='years', max_length=100, example='',
             help='Optional. Name of the academic year the class belongs to. Blank means the current year.'),
        _col('grade', required=True, lookup='grades', max_length=100, example='5',
             help='Class name or number as in the Classes and Sections sheet or already set up, for example 5 or Class 5.'),
        _col('section', required=True, max_length=10, example='A', help='Section name, for example A.'),
        _col('roll_number', max_length=20, example='12', help='Optional.'),
        _col('father_name', max_length=200, example='Rakesh Sharma',
             help='Optional. One parent login is created per row (father, else mother, else guardian).'),
        _col('mother_name', max_length=200, example='Sunita Sharma', help='Optional.'),
        _col('guardian_name', max_length=200, example='', help='Optional.'),
        _col('parent_phone', max_length=40, example='9876543210',
             help='10-digit mobile. Needed to create a parent login. Siblings sharing a phone share one parent login.'),
        _col('parent_email', max_length=254, example='rakesh@example.com', help='Optional.'),
        _col('address', max_length=255, example='12 Station Road, Korba', help='Optional.'),
        _col('blood_group', lookup='blood_groups', max_length=10, example='B+', help='Optional, for example B+.'),
        _col('admission_date', example='2024-04-01', help='Optional, defaults to today.'),
        _col('messaging_consent', max_length=10, example='',
             help='Optional. Yes if the parent agreed to WhatsApp/SMS notices, No if not. Blank leaves it unchanged.'),
        _col('rte', max_length=10, example='', help='Optional. Yes if admitted under the RTE 25% quota, No if not. Blank leaves it unchanged.'),
        _col('rte_reference_no', max_length=60, example='', help='Optional. The RTE allotment number, needed for the UDISE export when RTE is Yes.'),
        _col('social_category', max_length=20, example='', help='Optional: general, sc, st, obc, ews or other.'),
    )

    # ------------------------------------------------------------------ lookups
    def existing_count(self, organization):
        return Student.all_objects.filter(organization=organization, deleted_at__isnull=True).count()

    def lookup_values(self, organization):
        grades = Grade.objects.filter(academic_year__organization=organization).values_list('name', flat=True)
        years = AcademicYear.all_objects.filter(organization=organization).values_list('name', flat=True)
        return {'grades': sorted(set(grades)), 'years': list(years), 'genders': ['male', 'female', 'other'],
                'blood_groups': sorted(si.BLOOD_GROUPS)}

    # ------------------------------------------------------------------ class resolution (workbook, then database)
    def _section_indexes(self, ctx):
        """-> (per-year indexes, default year key, fallback index). Index: (grade key, section lower) -> Section/Planned."""
        by_year, merged = {}, si._section_index(ctx.organization)
        sections = (Section.objects.filter(academic_year__organization=ctx.organization, is_active=True,
                                           grade__is_active=True)
                    .exclude(academic_year__status='completed').select_related('grade', 'academic_year'))
        for sec in sections:
            idx = by_year.setdefault(acad.year_key(sec.academic_year.name), {})
            for key in _keys(sec.grade.name, sec.grade.number):
                idx.setdefault((key, sec.name.strip().lower()), sec)
        planned_all = {}
        for r in ctx.rows('classes_sections'):
            year_name = r.scratch.get('year_name')
            if not year_name:
                continue
            planned = PlannedSection(year_name, r.values['grade'], r.values['section'], r.scratch.get('number'))
            idx = by_year.setdefault(acad.year_key(year_name), {})
            for key in _keys(r.values['grade'], r.scratch.get('number')):
                idx.setdefault((key, r.values['section'].strip().lower()), planned)
                planned_all.setdefault((key, r.values['section'].strip().lower()), planned)
        fallback = dict(merged)
        for k, v in planned_all.items():
            fallback.setdefault(k, v)
        current = acad.sheet_current_year(ctx)
        default = acad.year_key(current.values['name']) if current is not None else None
        if default is None:
            db_current = acad.current_year(ctx)
            default = acad.year_key(db_current.name) if db_current is not None else None
        return by_year, default, fallback

    def _year_known(self, ctx, text):
        return acad.sheet_year(ctx, text) is not None or acad.year_key(text) in acad.year_index(ctx)

    def _make_lookup(self, ctx):
        by_year, default, fallback = self._section_indexes(ctx)

        def lookup(raw, grade_text, section_text):
            gkey, skey = si.norm_grade(grade_text), section_text.strip().lower()
            year_text = (raw.get('academic_year') or '').strip()
            if year_text:
                indexes = [by_year.get(acad.year_key(year_text), {})]
            else:
                indexes = [by_year.get(default, {}), fallback]
            for idx in indexes:
                if (gkey, skey) in idx:
                    return idx[(gkey, skey)], True
            return None, any(k[0] == gkey for idx in indexes for k in idx)
        return lookup

    # ------------------------------------------------------------------ run preparation
    def prepare(self, ctx):
        rows = ctx.sheets.get(self.key, [])
        for row in rows:
            people.normalise_raw(row, columns=tuple(c.name for c in self.columns if c.type == 'text'),
                                 number_columns=_NUMBER_COLUMNS)
        batch = [(row.number, dict(row.raw)) for row in rows]
        results, _ = si.validate_rows(ctx.organization, batch, update_existing=True,
                                      section_lookup=self._make_lookup(ctx))
        ctx._students_results = {r.number: r for r in results}
        people.declare_credentials(ctx)

    # ------------------------------------------------------------------ validation
    def validate_row(self, ctx, row):
        res = ctx._students_results[row.number]
        year_text = (row.raw.get('academic_year') or '').strip()
        year_bad = bool(year_text) and not self._year_known(ctx, year_text)
        if year_bad:
            row.error('academic_year', f'Academic year "{year_text}" was not found. Add it in the Academic Years sheet or fix the name.')
        if res.action == 'skip' and res.existing is None:
            row.error('admission_number', 'This is the template example row. Replace it with a real student or delete it.')
        for e in res.errors:
            if year_bad and e['field'] in ('grade', 'section'):
                continue
            row.error(e['field'], _plain(e['message']))
        for w in res.warnings:
            if not w['message'].startswith(_ALREADY_EXISTS):
                row.warn(w['field'], _plain(w['message']))
        row.scratch['res'] = res

    # ------------------------------------------------------------------ plan / apply
    def _real_section(self, ctx, section):
        """The database Section for a validation-time section (a PlannedSection exists once its row was applied)."""
        if isinstance(section, PlannedSection):
            year = acad.year_index(ctx).get(acad.year_key(section.academic_year.name))
            if year is None:
                year = AcademicYear.all_objects.filter(organization=ctx.organization,
                                                       name__iexact=section.academic_year.name).first()
            if year is None:
                return None
            grade = acad.find_grade(ctx.organization, year, section.grade.name, section.grade.number)
            if grade is None:
                return None
            return Section.objects.filter(grade=grade, academic_year=year, name__iexact=section.name) \
                .select_related('grade', 'academic_year').first()
        return Section.objects.filter(pk=section.pk, academic_year__organization=ctx.organization) \
            .select_related('grade', 'academic_year').first()

    @staticmethod
    def _student_changed(student, res, section_id):
        p, raw = res.parsed, res.raw
        if (student.first_name != raw['first_name'] or student.last_name != raw['last_name']
                or student.date_of_birth != p['date_of_birth'] or student.gender != p['gender']):
            return True
        if raw.get('roll_number', '').strip() and (student.roll_number or '') != raw['roll_number'].strip():
            return True
        if raw.get('address', '').strip() and student.address_line1 != raw['address'].strip():
            return True
        if p.get('blood_group') and student.blood_group != p['blood_group']:
            return True
        if p.get('admission_date') and student.admission_date != p['admission_date']:
            return True
        return student.current_section_id != section_id

    @staticmethod
    def _parent_changed(student, res, parents):
        pinfo = res.parsed.get('parent')
        if not pinfo:
            return False
        parent, _ = parents.find(pinfo['phone'], pinfo['email'])
        if parent is None:
            return True
        return not StudentParent.objects.filter(student=student, parent=parent).exists()

    def plan_row(self, ctx, row):
        res = row.scratch['res']
        existing = res.existing
        if existing is None:
            return 'create'
        section_id = getattr(res.section, 'pk', None)      # a PlannedSection never equals the student's section
        if self._student_changed(existing, res, section_id) or self._parent_changed(existing, res, people.parent_index(ctx)):
            return 'update'
        return 'unchanged'

    def apply_row(self, ctx, row):
        res = row.scratch['res']
        section = self._real_section(ctx, res.section)
        if section is None:
            raise RowError('The class and section for this student could not be found (its row in the Classes and '
                           'Sections sheet may have failed).')
        existing = Student.all_objects.filter(organization=ctx.organization,
                                              admission_number__iexact=res.raw['admission_number'].strip()).first()
        if existing is not None and getattr(existing, 'deleted_at', None) is not None:
            raise RowError(si.REMOVED_STUDENT_MESSAGE)  # never update (or silently keep deleted) a removed student
        res.section, res.existing = section, existing
        res.action = 'update' if existing is not None else 'create'
        parents = people.parent_index(ctx)
        if existing is not None and not self._student_changed(existing, res, section.pk) \
                and not self._parent_changed(existing, res, parents):
            return 'unchanged'
        try:
            outcome = si._write_row(ctx.organization, ctx.profile, res, parents, consent_source='onboarding')
        except si._RowFailed as exc:
            raise RowError(_plain(str(exc)))
        if outcome['parent_obj'] is not None:
            parents.add(outcome['parent_obj'])
        people.add_credentials(ctx, outcome['credentials'])
        return 'updated' if res.action == 'update' else 'created'


register(StudentsDataset())
