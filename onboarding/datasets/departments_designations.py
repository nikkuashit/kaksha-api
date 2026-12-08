"""Departments and designations in ONE sheet. Natural key: type + name.

``type`` says what the row is (department or designation). Department and Designation are separate tables, each unique
per school by name and by code. Neither model has a parent link: a designation is not stored under a department. The
``parent_department`` column is therefore only checked (a designation row naming an unknown department gets a warning)
and is never saved; it is there so the sheet reads naturally and for later use.
"""
import re

from hr.models import Department, Designation

from ..registry import Column, Dataset, RowError, register

DEPARTMENT_CATEGORIES = ('academic', 'non_academic', 'administrative')
DESIGNATION_CATEGORIES = ('teaching', 'non_teaching', 'administrative', 'management')
TYPES = ('department', 'designation')
MODELS = {'department': Department, 'designation': Designation}


def _generate_code(name, taken):
    words = re.findall(r'[A-Za-z0-9]+', name)
    base = ''.join(w[0] for w in words).upper() if len(words) > 1 else (words[0].upper() if words else 'CODE')
    if len(base) < 2 and words:
        base = ''.join(words).upper()
    base = (base or 'CODE')[:16]
    code, n = base, 1
    while code.lower() in taken:
        n += 1
        code = f'{base}{n}'
    return code


class DepartmentsDesignationsDataset(Dataset):
    key = 'departments_designations'
    label = 'Departments and designations'
    description = 'The departments (for example Mathematics, Administration) and job titles (Teacher, Principal) of your staff.'
    feeds = 'Staff directory, leave policies, holidays, approvals'
    sheet_name = 'Departments and Designations'
    order = 14
    natural_key = ('type', 'name')
    module_link = '/admin/hr/departments'
    columns = (
        Column('type', 'Type', required=True, type='choice', choices=TYPES, example='department',
               choice_aliases={'dept': 'department', 'title': 'designation', 'role': 'designation', 'post': 'designation'},
               help='department or designation. One row per department and one per designation.'),
        Column('name', 'Name', required=True, max_length=100, example='EXAMPLE Mathematics',
               help='Name of the department or designation. The same type and name updates that row.'),
        Column('code', 'Code', max_length=20, example='MATH', aliases=('short_code',),
               help='Short unique code (up to 20 characters). Blank creates one from the name for new rows and keeps the existing code otherwise.'),
        Column('parent_department', 'Department', lookup='departments', max_length=100, example='',
               aliases=('department', 'parent', 'parent_dept'),
               help='For a designation: the department it belongs to. Only checked, Kaksha does not store it. '
                    'Departments cannot be nested, leave it blank for them.'),
        Column('category', 'Category', type='choice', max_length=20,
               choices=(*DEPARTMENT_CATEGORIES, 'teaching', 'non_teaching', 'management'),
               choice_aliases={'non-academic': 'non_academic', 'non academic': 'non_academic',
                               'non-teaching': 'non_teaching', 'non teaching': 'non_teaching',
                               'admin': 'administrative'},
               example='academic',
               help='Department: academic, non_academic or administrative (default academic). '
                    'Designation: teaching, non_teaching, administrative or management (default teaching).'),
        Column('level', 'Level', type='int', min_value=1, max_value=99, example='1', aliases=('seniority',),
               help='Designations only: seniority, 1 is the lowest and higher is more senior (default 1).'),
        Column('can_approve_leave', 'Can approve leave', type='bool', example='No',
               help='Designations only: Yes if people with this title may approve leave of their team.'),
        Column('description', 'Description', example='', help='Optional note.'),
        Column('is_active', 'Active', type='bool', example='Yes',
               help='Yes or No. Blank keeps the existing value (new rows are active).'),
    )

    # ------------------------------------------------------------------ lookups
    def existing_count(self, organization):
        return (Department.all_objects.filter(organization=organization).count()
                + Designation.all_objects.filter(organization=organization).count())

    def lookup_values(self, organization):
        return {'departments': list(Department.all_objects.filter(organization=organization)
                                    .values_list('name', flat=True))}

    def _find(self, ctx, kind, name):
        return MODELS[kind].all_objects.filter(organization=ctx.organization, name__iexact=name).first()

    def _sheet_departments(self, ctx):
        return {r.values['name'].lower() for r in ctx.rows(self.key) if r.values.get('type') == 'department'}

    # ------------------------------------------------------------------ validate
    def validate_row(self, ctx, row):
        kind, name = row.values['type'], row.values['name']
        category = row.values.get('category')
        allowed = DEPARTMENT_CATEGORIES if kind == 'department' else DESIGNATION_CATEGORIES
        if category and category not in allowed:
            row.error('category', f'A {kind} category must be one of: ' + ', '.join(allowed) + '.')
        if kind == 'department':
            for col, label in (('level', 'Level'), ('can_approve_leave', 'Can approve leave')):
                if row.values.get(col) is not None:
                    row.warn(col, f'{label} only applies to designations and is ignored for departments.')
            if row.values.get('parent_department'):
                row.warn('parent_department', 'Departments cannot be nested inside another department. This is ignored.')
        else:
            parent = row.values.get('parent_department')
            if parent and self._find(ctx, 'department', parent) is None and parent.lower() not in self._sheet_departments(ctx):
                row.warn('parent_department', f'Department "{parent}" was not found. It is only a reference, so the '
                                              'designation is still imported.')
        code = row.values.get('code')
        if code:
            owner = self._code_owner(ctx, kind, code)
            if owner is not None and owner.lower() != name.lower():
                row.error('code', f'Code "{code}" is already used by the {kind} "{owner}". Each code can be used once.')
                return
            seen = ctx.memo('dd_codes', dict)
            first = seen.setdefault((kind, code.lower()), (name.lower(), row.number))
            if first[0] != name.lower():
                row.error('code', f'Code "{code}" is already used in row {first[1]} of this sheet.')

    def _code_owner(self, ctx, kind, code):
        other = MODELS[kind].all_objects.filter(organization=ctx.organization, code__iexact=code).first()
        return other.name if other else None

    # ------------------------------------------------------------------ plan / apply
    def _fields(self, row):
        kind, v = row.values['type'], row.values
        fields = {}
        if v.get('code'):
            fields['code'] = v['code']
        if v.get('category'):
            fields['department_type' if kind == 'department' else 'category'] = v['category']
        if v.get('description') is not None:
            fields['description'] = v['description']
        if v.get('is_active') is not None:
            fields['is_active'] = v['is_active']
        if kind == 'designation':
            if v.get('level') is not None:
                fields['level'] = v['level']
            if v.get('can_approve_leave') is not None:
                fields['can_approve_leave'] = v['can_approve_leave']
        return fields

    def plan_row(self, ctx, row):
        obj = self._find(ctx, row.values['type'], row.values['name'])
        if obj is None:
            return 'create'
        return 'update' if any(getattr(obj, k) != v for k, v in self._fields(row).items()) else 'unchanged'

    def _new_code(self, ctx, row):
        kind = row.values['type']
        taken = {c.lower() for c in MODELS[kind].all_objects.filter(organization=ctx.organization)
                 .values_list('code', flat=True)}
        taken |= {r.values['code'].lower() for r in ctx.rows(self.key)
                  if r.values.get('type') == kind and r.values.get('code')}
        return _generate_code(row.values['name'], taken)

    def apply_row(self, ctx, row):
        kind = row.values['type']
        obj = self._find(ctx, kind, row.values['name'])
        fields = self._fields(row)
        if obj is None:
            if 'code' not in fields:
                fields['code'] = self._new_code(ctx, row)
            if (MODELS[kind].all_objects.filter(organization=ctx.organization, code__iexact=fields['code']).exists()):
                raise RowError(f'Code "{fields["code"]}" is already used by another {kind}.')
            MODELS[kind].all_objects.create(organization=ctx.organization, name=row.values['name'], **fields)
            return 'created'
        changed = {k: v for k, v in fields.items() if getattr(obj, k) != v}
        if not changed:
            return 'unchanged'
        for k, v in changed.items():
            setattr(obj, k, v)
        obj.save()
        return 'updated'


register(DepartmentsDesignationsDataset())
