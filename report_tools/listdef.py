"""
Custom list builder: a WHITELIST of entities, columns and filters.

Nothing a client sends is ever used as a field path. A definition is
    {entity, columns: [column keys], filters: {filter key: value}}
and every key is looked up in the ENTITIES catalog below; unknown keys are rejected. Each column
is a small getter function, each filter maps to a fixed ORM lookup. Querysets always start from
`organization=<school>` so a list can never read another school's rows.

Deliberately NOT available (private or sensitive): medical/health data, blood group, ID-document
numbers, bank/salary data, custody/pickup restrictions, passwords, tokens, photos.

Who may use an entity: students -> any staff; staff, parents, fee_dues -> school admins only.
"""
import math
import uuid
from datetime import date

from accounts.permissions import get_role

STAFF_OR_ADMIN = ('school_staff', 'school_admin', 'super_admin')
ADMIN_ONLY = ('school_admin', 'super_admin')
PREVIEW_LIMIT = 100
HARD_ROW_LIMIT = 50000


class DefinitionError(ValueError):
    pass


class Col:
    def __init__(self, label, getter, kind='text'):
        self.label, self.getter, self.kind = label, getter, kind


class Flt:
    """kind: choice | date | uuid | text | bool | number. `lookup` is the fixed ORM lookup."""

    def __init__(self, label, kind, lookup, choices=None):
        self.label, self.kind, self.lookup, self.choices = label, kind, lookup, choices


def _date(d):
    return d.isoformat() if d else ''


# ------------------------------------------------------------------ students

def _students_qs(org):
    from academics.models import Student
    return Student.objects.filter(organization=org).select_related('current_section__grade', 'admission_category_tag').order_by(
        'current_section__grade__number', 'current_section__name', 'roll_number', 'first_name')


STUDENT_COLUMNS = {
    'admission_number': Col('Admission no', lambda s: s.admission_number),
    'roll_number': Col('Roll no', lambda s: s.roll_number or ''),
    'name': Col('Name', lambda s: s.full_name),
    'first_name': Col('First name', lambda s: s.first_name),
    'last_name': Col('Last name', lambda s: s.last_name),
    'class': Col('Class', lambda s: s.current_section.grade.name if s.current_section_id else ''),
    'section': Col('Section', lambda s: s.current_section.name if s.current_section_id else ''),
    'gender': Col('Gender', lambda s: s.gender or ''),
    'date_of_birth': Col('Date of birth', lambda s: _date(s.date_of_birth), 'date'),
    'admission_date': Col('Admission date', lambda s: _date(s.admission_date), 'date'),
    'status': Col('Status', lambda s: s.status),
    'email': Col('Email', lambda s: s.email),
    'phone': Col('Phone', lambda s: s.phone),
    'city': Col('City', lambda s: s.city),
    'state': Col('State', lambda s: s.state),
    'postal_code': Col('Postal code', lambda s: s.postal_code),
    'rte': Col('RTE admission', lambda s: 'Yes' if getattr(getattr(s, 'admission_category_tag', None), 'is_rte', False) else 'No'),
}
STUDENT_FILTERS = {
    'status': Flt('Status', 'choice', 'status', ['active', 'inactive', 'graduated', 'transferred', 'dropped']),
    'gender': Flt('Gender', 'text', 'gender'),
    'section': Flt('Section', 'uuid', 'current_section_id'),
    'grade': Flt('Class', 'uuid', 'current_section__grade_id'),
    'admission_from': Flt('Admitted from', 'date', 'admission_date__gte'),
    'admission_to': Flt('Admitted to', 'date', 'admission_date__lte'),
    'rte': Flt('RTE admissions only', 'bool', 'admission_category_tag__is_rte'),
    'search': Flt('Name or admission no contains', 'text', None),
}


def _students_search(qs, term):
    from django.db.models import Q
    return qs.filter(Q(first_name__icontains=term) | Q(last_name__icontains=term) | Q(admission_number__icontains=term))


# ------------------------------------------------------------------ staff

def _staff_qs(org):
    from hr.models import EmployeeProfile
    return EmployeeProfile.objects.filter(organization=org).select_related(
        'user', 'user__profile', 'department', 'designation').order_by('employee_code')


def _staff_phone(e):
    prof = getattr(e.user, 'profile', None)
    return prof.phone if prof else ''


STAFF_COLUMNS = {
    'employee_code': Col('Employee code', lambda e: e.employee_code),
    'name': Col('Name', lambda e: e.full_name),
    'email': Col('Email', lambda e: e.user.email),
    'phone': Col('Phone', _staff_phone),
    'department': Col('Department', lambda e: e.department.name if e.department_id else ''),
    'designation': Col('Designation', lambda e: e.designation.name if e.designation_id else ''),
    'employment_status': Col('Employment status', lambda e: e.employment_status),
    'employment_type': Col('Employment type', lambda e: e.employment_type),
    'joining_date': Col('Joining date', lambda e: _date(e.joining_date), 'date'),
}
STAFF_FILTERS = {
    'department': Flt('Department', 'uuid', 'department_id'),
    'designation': Flt('Designation', 'uuid', 'designation_id'),
    'employment_status': Flt('Employment status', 'choice', 'employment_status',
                             ['active', 'on_leave', 'resigned', 'terminated', 'retired']),
    'employment_type': Flt('Employment type', 'choice', 'employment_type',
                           ['permanent', 'contract', 'probation', 'temporary']),
    'joined_from': Flt('Joined from', 'date', 'joining_date__gte'),
    'joined_to': Flt('Joined to', 'date', 'joining_date__lte'),
    'search': Flt('Name or code contains', 'text', None),
}


def _staff_search(qs, term):
    from django.db.models import Q
    return qs.filter(Q(user__first_name__icontains=term) | Q(user__last_name__icontains=term)
                     | Q(employee_code__icontains=term))


# ------------------------------------------------------------------ parents

def _parents_qs(org):
    from academics.models import Parent
    return Parent.objects.filter(organization=org).prefetch_related('students').order_by('first_name', 'last_name')


def _children(p):
    return ', '.join(s.full_name for s in p.students.all() if getattr(s, 'organization_id', None) == p.organization_id)


PARENT_COLUMNS = {
    'name': Col('Name', lambda p: f'{p.first_name} {p.last_name}'.strip()),
    'relation': Col('Relation', lambda p: p.relation),
    'email': Col('Email', lambda p: p.email),
    'phone': Col('Phone', lambda p: p.phone),
    'alternate_phone': Col('Alternate phone', lambda p: p.alternate_phone),
    'occupation': Col('Occupation', lambda p: p.occupation),
    'city': Col('City', lambda p: p.city),
    'children': Col('Children', _children),
}
PARENT_FILTERS = {
    'relation': Flt('Relation', 'choice', 'relation', ['father', 'mother', 'guardian']),
    'city': Flt('City', 'text', 'city__icontains'),
    'section': Flt('Child in section', 'uuid', 'students__current_section_id'),
    'search': Flt('Name or phone contains', 'text', None),
}


def _parents_search(qs, term):
    from django.db.models import Q
    return qs.filter(Q(first_name__icontains=term) | Q(last_name__icontains=term) | Q(phone__icontains=term))


# ------------------------------------------------------------------ fee dues

def _dues_qs(org):
    from fees.models import StudentFee
    return StudentFee.objects.filter(student__organization=org, student__deleted_at__isnull=True).exclude(
        status='paid').select_related('student__current_section__grade', 'fee_structure__fee_type').order_by(
        'due_date', 'student__first_name')


def _days_overdue(f):
    return max((date.today() - f.due_date).days, 0)


DUES_COLUMNS = {
    'admission_number': Col('Admission no', lambda f: f.student.admission_number),
    'student': Col('Student', lambda f: f.student.full_name),
    'class': Col('Class', lambda f: f.student.current_section.full_name if f.student.current_section_id else ''),
    'fee_type': Col('Fee', lambda f: f.fee_structure.fee_type.name),
    'due_date': Col('Due date', lambda f: _date(f.due_date), 'date'),
    'final_amount': Col('Amount', lambda f: f'{f.final_amount:.2f}', 'number'),
    'paid_amount': Col('Paid', lambda f: f'{f.paid_amount:.2f}', 'number'),
    'balance': Col('Balance', lambda f: f'{f.balance:.2f}', 'number'),
    'status': Col('Status', lambda f: f.status),
    'days_overdue': Col('Days overdue', _days_overdue, 'number'),
}
DUES_FILTERS = {
    'status': Flt('Status', 'choice', 'status', ['pending', 'partial', 'overdue']),
    'section': Flt('Section', 'uuid', 'student__current_section_id'),
    'grade': Flt('Class', 'uuid', 'student__current_section__grade_id'),
    'due_from': Flt('Due from', 'date', 'due_date__gte'),
    'due_to': Flt('Due to', 'date', 'due_date__lte'),
    'overdue_only': Flt('Past due date only', 'bool', None),
    'min_balance': Flt('Balance at least', 'number', 'balance__gte'),
}

ENTITIES = {
    'students': {'label': 'Students', 'roles': STAFF_OR_ADMIN, 'qs': _students_qs,
                 'columns': STUDENT_COLUMNS, 'filters': STUDENT_FILTERS, 'search': _students_search},
    'staff': {'label': 'Staff', 'roles': ADMIN_ONLY, 'qs': _staff_qs,
              'columns': STAFF_COLUMNS, 'filters': STAFF_FILTERS, 'search': _staff_search},
    'parents': {'label': 'Parents', 'roles': ADMIN_ONLY, 'qs': _parents_qs,
                'columns': PARENT_COLUMNS, 'filters': PARENT_FILTERS, 'search': _parents_search},
    'fee_dues': {'label': 'Fee dues', 'roles': ADMIN_ONLY, 'qs': _dues_qs,
                 'columns': DUES_COLUMNS, 'filters': DUES_FILTERS, 'search': None},
}


# ------------------------------------------------------------------ public API

def allowed_entities(user):
    role = get_role(user)
    return {k: v for k, v in ENTITIES.items() if role in v['roles']}


def catalog(user):
    """What the builder UI may offer this user."""
    out = []
    for key, e in allowed_entities(user).items():
        out.append({
            'key': key, 'label': e['label'],
            'columns': [{'key': k, 'label': c.label, 'kind': c.kind} for k, c in e['columns'].items()],
            'filters': [{'key': k, 'label': f.label, 'kind': f.kind, 'choices': f.choices}
                        for k, f in e['filters'].items()],
        })
    return out


def _clean_filter(key, spec, value):
    if spec.kind == 'bool':
        return str(value).lower() in ('1', 'true', 'yes')
    if spec.kind == 'date':
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            raise DefinitionError(f'Filter {key}: expected a date (YYYY-MM-DD)')
    if spec.kind == 'uuid':
        try:
            return str(uuid.UUID(str(value)))
        except ValueError:
            raise DefinitionError(f'Filter {key}: expected a valid id')
    if spec.kind == 'number':
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise DefinitionError(f'Filter {key}: expected a number')
        if not math.isfinite(number):
            raise DefinitionError(f'Filter {key}: expected a finite number')
        return number
    value = str(value).strip()[:100]
    if spec.kind == 'choice' and value not in spec.choices:
        raise DefinitionError(f'Filter {key}: must be one of {", ".join(spec.choices)}')
    return value


def validate_definition(user, entity, columns, filters):
    """-> clean {'entity', 'columns', 'filters'} or raises DefinitionError (also for forbidden entity)."""
    spec = ENTITIES.get(entity) if isinstance(entity, str) else None
    if spec is None:
        raise DefinitionError('Unknown entity')
    if get_role(user) not in spec['roles']:
        raise DefinitionError('You are not allowed to build lists of this kind')
    if not isinstance(columns, list) or not columns:
        raise DefinitionError('Choose at least one column')
    seen, clean_cols = set(), []
    for c in columns:
        if not isinstance(c, str) or c not in spec['columns']:
            raise DefinitionError(f'Unknown column: {c!r}')
        if c not in seen:
            seen.add(c)
            clean_cols.append(c)
    if filters in (None, ''):
        filters = {}
    if not isinstance(filters, dict):
        raise DefinitionError('filters must be an object')
    clean_filters = {}
    for key, value in filters.items():
        if key not in spec['filters']:
            raise DefinitionError(f'Unknown filter: {key!r}')
        if value in (None, ''):
            continue
        v = _clean_filter(key, spec['filters'][key], value)
        clean_filters[key] = v.isoformat() if isinstance(v, date) else v
    return {'entity': entity, 'columns': clean_cols, 'filters': clean_filters}


def _queryset(org, d):
    from django.utils import timezone
    spec = ENTITIES[d['entity']]
    qs = spec['qs'](org)
    for key, raw in d['filters'].items():
        f = spec['filters'][key]
        if key == 'search':
            qs = spec['search'](qs, raw)
        elif key == 'overdue_only':
            if raw:
                qs = qs.filter(due_date__lt=timezone.localdate())
        else:
            value = date.fromisoformat(raw) if f.kind == 'date' else raw
            qs = qs.filter(**{f.lookup: value})
    return qs.distinct()


def count(org, d):
    return _queryset(org, d).count()


def run(org, d, limit=None):
    """-> (headers, rows, total). `d` must come from validate_definition."""
    spec = ENTITIES[d['entity']]
    qs = _queryset(org, d)
    total = qs.count()
    cap = min(limit or HARD_ROW_LIMIT, HARD_ROW_LIMIT)
    cols = [spec['columns'][c] for c in d['columns']]
    rows = [[c.getter(obj) for c in cols] for obj in qs[:cap]]
    return [c.label for c in cols], rows, total


def title_for(d):
    return f"{ENTITIES[d['entity']]['label']} list"
