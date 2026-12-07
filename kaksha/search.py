"""
Global search: GET /search/?q=...&types=students,staff,parents&limit=&include_inactive=1

People search only. Page search ("fees", "timetable", ...) is a static registry in
the web app (src/lib/searchPages.ts), so no API call is needed for it; `pages`
is accepted in `types` and ignored here.

Scope and visibility (always inside the caller's school):

    school_admin / super_admin (school selected)
        students (name, admission no, roll no, class, parent phone/email),
        parents  (name, phone, email),
        staff    (name, employee code, department, designation)
    school_staff
        students (same matching as admin, all in the school),
        parents  (name, phone; phone shown masked to the last 4 digits),
        staff    (name, designation; no code/department/contact)
    parent   only their own linked children (name, admission no, roll no, class)
    student, driver, anything else: no people results

Ranking: exact admission number / phone / employee code (0) > prefix (1) >
contains (2). Case-insensitive. Accents in the query are folded as well
(the original and the folded form are both tried), which is as far as a
portable `icontains` goes without a DB extension.

Query budget: one query per type (+ one small prefetch for parent subtitles).
"""
import re
import unicodedata

from django.db.models import Case, Exists, IntegerField, OuterRef, Q, Value, When
from django.db.models.functions import Concat
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import ADMIN_ROLES, PARENT, SCHOOL_STAFF, get_role
from tenants.mixins import require_organization
from tenants.permissions import IsSameTenant

MIN_QUERY_LENGTH = 2
MAX_PER_TYPE = 8
PEOPLE_TYPES = ('students', 'parents', 'staff')
ALL_TYPES = PEOPLE_TYPES + ('pages',)

_PHONEISH = re.compile(r'^[\d\s+\-()]{2,}$')


def fold(text):
    """Lower-case and strip accents/diacritics."""
    decomposed = unicodedata.normalize('NFKD', text)
    return ''.join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _variants(q):
    """Distinct spellings of the query to try (original, accent-folded)."""
    out = [q]
    folded = fold(q)
    if folded != q.casefold() and folded not in out:
        out.append(folded)
    return out


def _has_field(model, name):
    try:
        model._meta.get_field(name)
        return True
    except Exception:
        return False


def _live(qs):
    """Exclude soft-deleted rows, but only if the model has `deleted_at` yet."""
    if _has_field(qs.model, 'deleted_at'):
        return qs.filter(deleted_at__isnull=True)
    return qs


def mask_phone(phone):
    digits = re.sub(r'\D', '', phone or '')
    if not digits:
        return ''
    return '******' + digits[-4:] if len(digits) > 4 else digits


def _any(variants, lookup_fields, op):
    """OR together `<field>__<op>=<variant>` over fields and spellings."""
    q = Q()
    for field in lookup_fields:
        for v in variants:
            q |= Q(**{f'{field}__{op}': v})
    return q


def _ranked(exact, prefix, contains):
    """Annotate-ready rank expression and the overall match filter."""
    rank = Case(
        When(exact, then=Value(0)),
        When(prefix, then=Value(1)),
        default=Value(2),
        output_field=IntegerField(),
    )
    return rank, (exact | prefix | contains)


# --------------------------------------------------------------------------- students
def _student_queryset(request, org, role):
    from academics.models import Student, StudentParent

    qs = _live(Student.all_objects.filter(organization=org))
    if role == PARENT:
        mine = StudentParent.objects.filter(
            student=OuterRef('pk'), parent__user_profile__user=request.user,
            parent__organization=org,
        )
        qs = qs.filter(Exists(mine))
    return qs


def search_students(request, org, role, q, limit, include_inactive):
    from academics.models import StudentParent

    qs = _student_queryset(request, org, role)
    if not (include_inactive and role in ADMIN_ROLES + (SCHOOL_STAFF,)):
        qs = qs.filter(status='active')

    v = _variants(q)
    qs = qs.annotate(_full=Concat('first_name', Value(' '), 'last_name'),
                     _klass=Concat('current_section__grade__name', Value(' '), 'current_section__name'))
    exact = _any(v, ['admission_number'], 'iexact')
    prefix = (_any(v, ['first_name', 'last_name', '_full', 'admission_number'], 'istartswith')
              | _any(v, ['roll_number'], 'iexact'))
    contains = (_any(v, ['first_name', 'last_name', '_full', 'admission_number', 'roll_number',
                         'current_section__name', 'current_section__grade__name', '_klass'], 'icontains'))

    if role in ADMIN_ROLES + (SCHOOL_STAFF,):
        links = StudentParent.objects.filter(student=OuterRef('pk'), parent__organization=org)
        if _PHONEISH.match(q):
            digits = re.sub(r'\D', '', q)
            if len(digits) >= 2:
                if len(digits) >= 10:
                    exact |= Exists(links.filter(parent__phone__endswith=digits[-10:]))
                contains |= Exists(links.filter(parent__phone__contains=digits))
        if role in ADMIN_ROLES:
            contains |= Exists(links.filter(_any(v, ['parent__email'], 'icontains')))

    rank, match = _ranked(exact, prefix, contains)
    rows = list(qs.filter(match).annotate(_rank=rank).select_related('current_section__grade')
                .order_by('_rank', 'first_name', 'last_name', 'id')[:limit])

    results = []
    for s in rows:
        klass = ''
        if s.current_section_id:
            klass = f'{s.current_section.grade.name} - {s.current_section.name}'
        sub = f'Adm. {s.admission_number}'
        if s.roll_number:
            sub += f' · Roll {s.roll_number}'
        active = s.status == 'active'
        results.append({
            'type': 'student', 'id': str(s.id),
            'title': f'{s.first_name} {s.last_name}'.strip(),
            'subtitle': sub,
            'badge': klass or ('' if active else s.get_status_display()),
            'url': _student_url(role, s),
            'active': active,
        })
    return results


def _student_url(role, s):
    if role in ADMIN_ROLES:
        return f'/admin/students?search={s.admission_number}'
    if role == PARENT:
        return f'/parent/child/{s.id}'
    return '/staff/classes'


# --------------------------------------------------------------------------- parents
def search_parents(request, org, role, q, limit, include_inactive):
    from academics.models import Parent, StudentParent

    qs = _live(Parent.all_objects.filter(organization=org))
    if not (include_inactive and role in ADMIN_ROLES + (SCHOOL_STAFF,)):
        qs = qs.filter(is_active=True)
    if role == SCHOOL_STAFF:
        # staff only see parents of students in their school (never orphan contacts)
        qs = qs.filter(Exists(StudentParent.objects.filter(parent=OuterRef('pk'))))

    v = _variants(q)
    qs = qs.annotate(_full=Concat('first_name', Value(' '), 'last_name'))
    exact = Q(pk__in=[])
    prefix = _any(v, ['first_name', 'last_name', '_full'], 'istartswith')
    contains = _any(v, ['first_name', 'last_name', '_full'], 'icontains')
    if _PHONEISH.match(q):
        digits = re.sub(r'\D', '', q)
        if len(digits) >= 2:
            if len(digits) >= 10:
                exact |= Q(phone__endswith=digits[-10:]) | Q(alternate_phone__endswith=digits[-10:])
            contains |= Q(phone__contains=digits) | Q(alternate_phone__contains=digits)
    if role in ADMIN_ROLES:
        prefix |= _any(v, ['email'], 'istartswith')
        contains |= _any(v, ['email'], 'icontains')

    rank, match = _ranked(exact, prefix, contains)
    rows = list(qs.filter(match).annotate(_rank=rank)
                .order_by('_rank', 'first_name', 'last_name', 'id')[:limit])

    children = {}
    if rows:
        for link in (StudentParent.objects.filter(parent__in=[p.id for p in rows])
                     .select_related('student').order_by('student__first_name')):
            children.setdefault(link.parent_id, []).append(link.student)

    results = []
    for p in rows:
        kids = children.get(p.id, [])
        names = ', '.join(f'{k.first_name} {k.last_name}'.strip() for k in kids[:2])
        if len(kids) > 2:
            names += f' +{len(kids) - 2}'
        phone = p.phone if role in ADMIN_ROLES else mask_phone(p.phone)
        parts = [f'{p.get_relation_display()} of {names}' if names else p.get_relation_display(), phone]
        results.append({
            'type': 'parent', 'id': str(p.id),
            'title': f'{p.first_name} {p.last_name}'.strip(),
            'subtitle': ' · '.join(x for x in parts if x),
            'badge': 'Parent',
            'url': _parent_url(role, p, kids),
            'active': p.is_active,
        })
    return results


def _parent_url(role, p, kids):
    if role in ADMIN_ROLES:
        if kids:
            return f'/admin/students?search={kids[0].admission_number}'
        return f'/admin/users?search={p.email}'
    return '/staff/classes'


# --------------------------------------------------------------------------- staff
def search_staff(request, org, role, q, limit, include_inactive):
    from hr.models import EmployeeProfile

    qs = _live(EmployeeProfile.all_objects.filter(organization=org)).select_related(
        'user', 'designation', 'department')
    if not (include_inactive and role in ADMIN_ROLES + (SCHOOL_STAFF,)):
        qs = qs.filter(employment_status='active', user__is_active=True)

    v = _variants(q)
    qs = qs.annotate(_full=Concat('user__first_name', Value(' '), 'user__last_name'))
    name_fields = ['user__first_name', 'user__last_name', '_full']
    exact = Q(pk__in=[])
    prefix = _any(v, name_fields, 'istartswith')
    contains = _any(v, name_fields + ['designation__name'], 'icontains')
    if role in ADMIN_ROLES:
        exact = _any(v, ['employee_code'], 'iexact')
        prefix |= _any(v, ['employee_code'], 'istartswith')
        contains |= _any(v, ['employee_code', 'department__name'], 'icontains')

    rank, match = _ranked(exact, prefix, contains)
    rows = list(qs.filter(match).annotate(_rank=rank)
                .order_by('_rank', 'user__first_name', 'user__last_name', 'id')[:limit])

    results = []
    for e in rows:
        name = e.user.get_full_name() or e.user.username
        designation = e.designation.name if e.designation_id else ''
        if role in ADMIN_ROLES:
            sub = ' · '.join(x for x in (designation, e.department.name if e.department_id else '',
                                         e.employee_code) if x)
            url = f'/admin/employees?search={e.employee_code}'
        else:
            sub, url = designation, None   # no staff directory page for teachers
        results.append({
            'type': 'staff', 'id': str(e.id), 'title': name, 'subtitle': sub,
            'badge': 'Staff', 'url': url, 'active': e.employment_status == 'active',
        })
    return results


_SEARCHERS = {'students': search_students, 'parents': search_parents, 'staff': search_staff}

# which people types each role may ever search
_ROLE_TYPES = {
    **{r: ('students', 'parents', 'staff') for r in ADMIN_ROLES},
    SCHOOL_STAFF: ('students', 'parents', 'staff'),
    PARENT: ('students',),
}


class GlobalSearchView(APIView):
    permission_classes = [IsAuthenticated, IsSameTenant]

    def get(self, request):
        org = require_organization(request)
        role = get_role(request.user)
        q = ' '.join((request.query_params.get('q') or '').split())

        raw_types = request.query_params.get('types')
        asked = [t.strip() for t in raw_types.split(',')] if raw_types else list(PEOPLE_TYPES)
        allowed = _ROLE_TYPES.get(role, ())
        types = [t for t in PEOPLE_TYPES if t in asked and t in allowed]

        try:
            limit = int(request.query_params.get('limit', MAX_PER_TYPE))
        except (TypeError, ValueError):
            limit = MAX_PER_TYPE
        limit = max(1, min(limit, MAX_PER_TYPE))
        include_inactive = request.query_params.get('include_inactive') in ('1', 'true', 'True')

        body = {'query': q, 'limit': limit, 'types': types, 'results': [], 'counts': {}}
        if len(q) < MIN_QUERY_LENGTH:
            body['detail'] = f'Type at least {MIN_QUERY_LENGTH} characters.'
            return Response(body)

        for t in types:
            found = _SEARCHERS[t](request, org, role, q, limit, include_inactive)
            body['counts'][t] = len(found)
            body['results'].extend(found)
        return Response(body)
