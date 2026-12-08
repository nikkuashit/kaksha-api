"""Staff: one row per employee. Natural key: employee code (unique per school).

Creates the login (User), the UserProfile (role, phone, personal details) and the HR EmployeeProfile (code, department,
designation, joining date, reporting manager). Generated usernames and one-time passwords are handed to the client in the
commit response (``extras``), exactly like the student import: they are never stored or audit-logged.

Notes on the models:
* The ``hr`` signal creates an EmployeeProfile (with a default "Administration" department and "Staff" designation) when a
  school_staff / school_admin profile is saved. To avoid that side effect the EmployeeProfile is created FIRST, so the
  signal finds it and does nothing. Counsellor / clerk / accountant / nurse have no signal; they get an EmployeeProfile too.
* There is no qualification field on any staff model, so the sheet has none. ``driver`` accounts cannot be created through
  the admin API either, so the role list is the one the admin API allows.
* Leave balances are not touched here: the HR module creates them from the leave policies the first time they are read.
* Email addresses are unique across the whole platform (as in the admin API), usernames are generated and unique.
"""
import re

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from academics.student_import import normalize_phone
from accounts.models import UserProfile
from accounts.utils import generate_password, generate_username
from hr.models import Department, Designation, EmployeeProfile

from ..registry import Column, Dataset, RowError, register

ROLES = ('school_staff', 'school_admin', 'counsellor', 'clerk', 'accountant', 'nurse')
CREDENTIAL_COLUMNS = ['employee_code', 'name', 'role', 'username', 'password', 'phone', 'email']
OLD_YEAR, FUTURE_YEAR = 1930, 2100


class StaffDataset(Dataset):
    key = 'staff'
    label = 'Staff'
    description = 'Teachers and other employees. A login is created for each new person and a credentials sheet is downloaded after the import.'
    feeds = 'Class teachers, timetable, attendance, leave, payroll, ID cards'
    sheet_name = 'Staff'
    order = 15
    soft_depends_on = ('departments_designations',)
    natural_key = ('employee_code',)
    module_link = '/admin/hr/employees'
    columns = (
        Column('employee_code', 'Employee code', required=True, max_length=50, example='EXAMPLE-T001',
               aliases=('employee_id', 'emp_code', 'staff_code'),
               help='Unique code of the employee in your school. The same code updates that person.'),
        Column('first_name', 'First name', required=True, max_length=150, example='Asha', help='First name.'),
        Column('last_name', 'Last name', max_length=150, example='Verma', help='Last name (optional).'),
        Column('role', 'Role', type='choice', choices=ROLES, example='school_staff', aliases=('user_role',),
               choice_aliases={'teacher': 'school_staff', 'staff': 'school_staff', 'admin': 'school_admin',
                               'administrator': 'school_admin', 'office clerk': 'clerk', 'school nurse': 'nurse'},
               help='school_staff (teacher), school_admin, counsellor, clerk, accountant or nurse. Blank means school_staff.'),
        Column('email', 'Email', max_length=254, example='asha.verma@example.com',
               help='Optional but recommended. Must not be used by another account.'),
        Column('phone', 'Phone', max_length=20, example='9876543210', aliases=('mobile',),
               help='10-digit mobile number (+91 and spaces are fine).'),
        Column('department', 'Department', lookup='departments', max_length=100, example='',
               help='Name of a department (see Departments and Designations). Unknown names are skipped with a note.'),
        Column('designation', 'Designation', lookup='designations', max_length=100, example='',
               help='Job title, for example Teacher. Unknown names are skipped with a note.'),
        Column('joining_date', 'Joining date', type='date', min_value=1950, example='2020-06-01', aliases=('date_of_joining',),
               help='YYYY-MM-DD. Blank means today for new employees.'),
        Column('employment_type', 'Employment type', type='choice', choices=('permanent', 'contract', 'probation', 'temporary'),
               example='permanent', help='permanent, contract, probation or temporary. Blank means permanent for new employees.'),
        Column('gender', 'Gender', type='choice', choices=('male', 'female', 'other'),
               choice_aliases={'m': 'male', 'f': 'female'}, example='female', help='male, female or other.'),
        Column('date_of_birth', 'Date of birth', type='date', min_value=OLD_YEAR, aliases=('dob',), example='1990-08-15',
               help='YYYY-MM-DD.'),
        Column('reports_to', 'Reporting manager', max_length=50, example='', aliases=('reports_to_code', 'manager', 'manager_code'),
               help='Employee code of the manager (in this sheet or already in Kaksha). Skipped with a note if not found.'),
        Column('address', 'Address', example='', help='Street address (optional).'),
        Column('city', 'City', max_length=100, example='', help='Optional.'),
        Column('state', 'State', max_length=100, example='', help='Optional.'),
        Column('postal_code', 'PIN code', max_length=20, example='', aliases=('pincode', 'postal'), help='Optional.'),
    )

    # ------------------------------------------------------------------ lookups
    def existing_count(self, organization):
        return EmployeeProfile.all_objects.filter(organization=organization, deleted_at__isnull=True).count()

    def lookup_values(self, organization):
        return {
            'departments': list(Department.all_objects.filter(organization=organization).values_list('name', flat=True)),
            'designations': list(Designation.all_objects.filter(organization=organization).values_list('name', flat=True)),
        }

    def _employee(self, ctx, code):
        return (EmployeeProfile.all_objects.filter(organization=ctx.organization, employee_code__iexact=code)
                .select_related('user').first())

    def _sheet_names(self, ctx, kind):
        return {r.values['name'].lower(): r.values['name'] for r in ctx.rows('departments_designations')
                if r.values.get('type') == kind}

    def _graph(self, ctx):
        """employee code (lower) -> manager code (lower): the database overlaid with this sheet."""
        def build():
            graph = {e.employee_code.lower(): e.reports_to.employee_code.lower()
                     for e in EmployeeProfile.all_objects.filter(organization=ctx.organization, reports_to__isnull=False,
                                                                 deleted_at__isnull=True).select_related('reports_to')}
            for r in ctx.rows(self.key, valid_only=False):       # raw text: rows later in the sheet are not parsed yet
                code, boss = r.raw.get('employee_code', '').strip().lower(), r.raw.get('reports_to', '').strip().lower()
                if code and boss:
                    graph[code] = boss
            return graph
        return ctx.memo('staff_graph', build)

    def prepare(self, ctx):
        # Declare the credentials file in every run so that the FIRST commit chunk (offset 0) always carries its header
        # row, even when the first staff row only comes in a later chunk (other sheets are applied before this one).
        ctx.add_extra('staff_credentials', 'kaksha_staff_logins.csv', CREDENTIAL_COLUMNS)

    # ------------------------------------------------------------------ validate
    def validate_row(self, ctx, row):
        v = row.values
        code = v['employee_code']
        existing = self._employee(ctx, code)
        row.scratch['existing'] = existing
        user = None
        if existing is not None:
            if existing.deleted_at is not None:
                row.error('employee_code', f'Employee "{code}" was removed earlier. Restore them in Staff first, or use a different code.')
                return
            user = existing.user
            profile = UserProfile.objects.filter(user=user, organization=ctx.organization).first()
            if profile is None:
                row.error('employee_code', f'Employee "{code}" has no account in this school and cannot be updated here.')
                return
            if profile.role not in ROLES:
                row.error('employee_code', f'"{code}" belongs to a {profile.role} account, not to a staff member.')
                return
            if v.get('role') and v['role'] != profile.role and ctx.user is not None and user.pk == ctx.user.pk:
                row.error('role', 'You cannot change your own role.')
                return
        elif not v.get('role'):
            row.values['role'] = 'school_staff'

        email = v.get('email')
        if email:
            try:
                validate_email(email)
            except ValidationError:
                row.error('email', 'This is not a valid email address.')
            else:
                clash = User.objects.filter(email__iexact=email)
                if user is not None:
                    clash = clash.exclude(pk=user.pk)
                seen = ctx.memo('staff_emails', dict)
                if clash.exists():
                    row.error('email', 'This email is already used by another account.')
                elif email.lower() in seen:
                    row.error('email', f'This email is already used in row {seen[email.lower()]} of this sheet.')
                else:
                    seen[email.lower()] = row.number
        if v.get('phone'):
            phone = normalize_phone(v['phone'])
            if phone is None:
                row.error('phone', 'Phone must be a 10-digit mobile number (for example 9876543210).')
            else:
                row.values['phone'] = phone
                taken = UserProfile.objects.filter(organization=ctx.organization, phone=phone)
                if user is not None:
                    taken = taken.exclude(user=user)
                seen = ctx.memo('staff_phones', dict)
                if taken.exists() or phone in seen:
                    row.warn('phone', 'This phone number is already used by another person. It is imported anyway.')
                seen.setdefault(phone, row.number)
        if v.get('date_of_birth') and v['date_of_birth'] >= ctx.today:
            row.error('date_of_birth', 'Date of birth must be in the past.')
        if v.get('joining_date') and v['joining_date'].year > ctx.today.year + 1:
            row.error('joining_date', 'Joining date is too far in the future.')
        if v.get('date_of_birth') and v.get('joining_date') and v['joining_date'] <= v['date_of_birth']:
            row.error('joining_date', 'Joining date must be after the date of birth.')

        row.scratch['pending'] = []     # departments / designations that only exist in this workbook
        for col, model, kind in (('department', Department, 'department'), ('designation', Designation, 'designation')):
            name = v.get(col)
            if not name:
                continue
            if model.all_objects.filter(organization=ctx.organization, name__iexact=name).exists():
                continue
            if name.lower() in self._sheet_names(ctx, kind):
                row.scratch['pending'].append(col)
            else:
                row.warn(col, f'{kind.capitalize()} "{name}" was not found, so it is left blank. Add it in the '
                              'Departments and Designations sheet.')
                row.values[col] = None

        manager = v.get('reports_to')
        row.scratch['manager_pending'] = False
        if manager:
            if manager.lower() == code.lower():
                row.warn('reports_to', 'An employee cannot report to themselves. The reporting manager is left blank.')
                row.values['reports_to'] = None
            else:
                in_db = EmployeeProfile.all_objects.filter(organization=ctx.organization, employee_code__iexact=manager,
                                                           deleted_at__isnull=True).exists()
                in_sheet = any(r.raw.get('employee_code', '').strip().lower() == manager.lower()
                               for r in ctx.rows(self.key, valid_only=False))
                if not in_db and not in_sheet:
                    row.warn('reports_to', f'Manager "{manager}" was not found in Kaksha or in this sheet, so the '
                                           'reporting manager is left blank.')
                    row.values['reports_to'] = None
                elif self._cycle(ctx, code, manager):
                    row.warn('reports_to', f'"{manager}" already reports (directly or not) to this employee. '
                                           'The reporting manager is left blank.')
                    row.values['reports_to'] = None
                else:
                    row.scratch['manager_pending'] = not in_db

    def _cycle(self, ctx, code, manager):
        graph, seen, current = self._graph(ctx), set(), manager.lower()
        while current and current not in seen:
            if current == code.lower():
                return True
            seen.add(current)
            current = graph.get(current)
        return False

    # ------------------------------------------------------------------ fields
    def _refs(self, ctx, row):
        """Resolved department / designation / manager objects (fresh lookups)."""
        v, org = row.values, ctx.organization
        refs = {}
        if v.get('department'):
            refs['department'] = Department.all_objects.filter(organization=org, name__iexact=v['department']).first()
        if v.get('designation'):
            refs['designation'] = Designation.all_objects.filter(organization=org, name__iexact=v['designation']).first()
        if v.get('reports_to'):
            refs['reports_to'] = EmployeeProfile.all_objects.filter(
                organization=org, employee_code__iexact=v['reports_to'], deleted_at__isnull=True).first()
        return {k: o for k, o in refs.items() if o is not None}

    def _wanted(self, ctx, row):
        """-> (user_fields, profile_fields, employee_fields) the sheet wants set (blank cell = not listed)."""
        v, refs = row.values, self._refs(ctx, row)
        user = {k: v[k] for k in ('first_name', 'last_name', 'email') if v.get(k)}
        profile = {k: v[k] for k in ('role', 'phone', 'gender', 'date_of_birth', 'address', 'city', 'state', 'postal_code')
                   if v.get(k)}
        profile['employee_id'] = v['employee_code']
        if 'department' in refs:
            profile['department'] = refs['department'].name
        if 'designation' in refs:
            profile['designation'] = refs['designation'].name
        emp = dict(refs)
        for k in ('joining_date', 'employment_type'):
            if v.get(k):
                emp[k] = v[k]
        return user, profile, emp

    # ------------------------------------------------------------------ plan / apply
    def plan_row(self, ctx, row):
        existing = row.scratch.get('existing')
        if existing is None:
            return 'create'
        if row.scratch.get('pending') or row.scratch.get('manager_pending'):
            return 'update'
        user, profile, emp = self._wanted(ctx, row)
        prof = UserProfile.objects.get(user=existing.user)
        changed = (any(getattr(existing.user, k) != x for k, x in user.items())
                   or any(getattr(prof, k) != x for k, x in profile.items())
                   or any(getattr(existing, k) != x for k, x in emp.items()))
        return 'update' if changed else 'unchanged'

    def apply_row(self, ctx, row):
        v = row.values
        existing = self._employee(ctx, v['employee_code'])
        user_f, prof_f, emp_f = self._wanted(ctx, row)
        for col in row.scratch.get('pending', []):
            if v.get(col) and col not in emp_f:
                raise RowError(f'{col.capitalize()} "{v[col]}" could not be created (see its row in the '
                               'Departments and Designations sheet).')
        if v.get('reports_to') and 'reports_to' not in emp_f and not row.scratch.get('manager_pending'):
            raise RowError(f'Manager "{v["reports_to"]}" was not found.')
        if existing is None:
            outcome = self._create(ctx, row, user_f, prof_f, emp_f)
        else:
            outcome = self._update(ctx, existing, user_f, prof_f, emp_f)
        employee = self._employee(ctx, v['employee_code'])
        self._link_waiting_subordinates(ctx, employee)
        return outcome

    def _create(self, ctx, row, user_f, prof_f, emp_f):
        from datetime import date
        v = row.values
        role = v.get('role') or 'school_staff'
        if v.get('email') and User.objects.filter(email__iexact=v['email']).exists():
            raise RowError('This email is already used by another account.')
        username = generate_username(role, v['employee_code'])
        password = generate_password()
        user = User.objects.create_user(
            username=username, email=v.get('email') or '', password=password,
            first_name=v['first_name'][:150], last_name=(v.get('last_name') or '')[:150], is_active=True, is_staff=False)
        # EmployeeProfile first: the hr signal then sees it and does not create a default department / designation.
        EmployeeProfile.all_objects.create(
            organization=ctx.organization, user=user, employee_code=v['employee_code'],
            joining_date=v.get('joining_date') or date.today(), employment_type=v.get('employment_type') or 'permanent',
            **{k: o for k, o in emp_f.items() if k in ('department', 'designation', 'reports_to')})
        profile_fields = {k: x for k, x in prof_f.items() if k != 'role'}
        UserProfile.objects.create(user=user, organization=ctx.organization, role=role, must_change_password=True,
                                   **profile_fields)
        # Last step: the secret is only handed out once the whole row is saved.
        ctx.add_extra('staff_credentials', 'kaksha_staff_logins.csv', CREDENTIAL_COLUMNS, [{
            'employee_code': v['employee_code'], 'name': f'{v["first_name"]} {v.get("last_name") or ""}'.strip(),
            'role': role, 'username': username, 'password': password, 'phone': v.get('phone') or '',
            'email': v.get('email') or ''}])
        return 'created'

    def _update(self, ctx, employee, user_f, prof_f, emp_f):
        user = employee.user
        profile = UserProfile.objects.filter(user=user, organization=ctx.organization).first()
        if profile is None:
            raise RowError('This employee has no account in this school.')
        changed = False
        for obj, fields in ((user, user_f), (profile, prof_f), (employee, emp_f)):
            diff = {k: x for k, x in fields.items() if getattr(obj, k) != x}
            if diff:
                for k, x in diff.items():
                    setattr(obj, k, x)
                obj.save()
                changed = True
        return 'updated' if changed else 'unchanged'

    def _link_waiting_subordinates(self, ctx, employee):
        """A manager listed AFTER the people reporting to them could not be linked when those rows were applied:
        link them now. Only rows of this workbook that name this employee as manager and are not yet linked."""
        code = employee.employee_code.lower()
        for r in ctx.rows(self.key):
            if (r.values.get('reports_to') or '').lower() != code:
                continue
            sub = EmployeeProfile.all_objects.filter(organization=ctx.organization,
                                                     employee_code__iexact=r.values['employee_code'],
                                                     deleted_at__isnull=True).first()
            if sub is not None and sub.reports_to_id != employee.pk and sub.pk != employee.pk:
                sub.reports_to = employee
                sub.save(update_fields=['reports_to'])


register(StaffDataset())
