"""Leave types and leave policies on ONE sheet.

``kind`` says what a row is:

* ``leave_type``   -> hr.LeaveType (natural key: code, unique per school; the name must be unique too)
* ``leave_policy`` -> hr.LeavePolicy (natural key: leave type + policy name): yearly quota, accrual, proration,
                      carry-forward, encashment, validity and the designations it applies to.
                      List the leave types ABOVE the policies that use them (rows are applied in file order);
                      a policy may also use a leave type that already exists.

No leave balances are created: LeavePolicy.save() has no side effects (balances are made by the HR leave balance
tools), so nothing is generated here.

Model limits: policies are scoped by designation only (no department/role scope) and there are no probation rules.
Holidays are unrelated to leave: LeaveRequest counts every calendar day between the dates, public holidays included.
The only holiday/leave link is ``is_applyable = No``: a calendar-only type (Summer Break) that staff cannot apply for.
"""
import re
from datetime import date
from decimal import Decimal

from hr.models import Designation, LeavePolicy, LeaveType

from ..registry import Column, Dataset, RowError, register

KINDS = ('leave_type', 'leave_policy')
Q1 = Decimal('0.1')
PRORATIONS = tuple(k for k, _ in LeavePolicy.PRORATION_METHODS)
CARRY = tuple(k for k, _ in LeavePolicy.CARRYFORWARD_TYPES)
ACCRUAL = tuple(k for k, _ in LeavePolicy.ACCRUAL_TYPES)
TYPE_ONLY = ('code', 'description', 'is_paid', 'requires_document', 'min_days_notice', 'max_consecutive_days',
             'applicable_gender', 'color', 'is_applyable', 'display_order')
POLICY_ONLY = ('leave_type', 'annual_quota', 'accrual_type', 'proration_method', 'carryforward_type',
               'max_carryforward_days', 'carryforward_expiry_months', 'allow_encashment',
               'min_balance_for_encashment', 'max_encashment_days', 'effective_from', 'effective_to', 'designations')


def _q1(value):
    return None if value is None else Decimal(value).quantize(Q1)


def _split(text):
    return [p.strip() for p in (text or '').replace(';', ',').split(',') if p.strip()]


class LeaveTypesPoliciesDataset(Dataset):
    key = 'leave_types_policies'
    label = 'Leave types and policies'
    description = 'Leave types (Casual, Sick...) and the yearly leave policy of each. One row per leave type or per policy.'
    feeds = 'Staff leave requests, leave balances, HR reports'
    sheet_name = 'Leave Types and Policies'
    order = 85
    soft_depends_on = ('departments_designations', 'holidays')
    natural_key = ('kind', 'leave_type', 'name')
    module_link = '/admin/hr/leave'
    columns = (
        Column('kind', 'Kind', required=True, type='choice', choices=KINDS, example='leave_type',
               choice_aliases={'type': 'leave_type', 'leave type': 'leave_type', 'policy': 'leave_policy',
                               'leave policy': 'leave_policy'},
               help='leave_type = a kind of leave; leave_policy = the yearly rules of a leave type.'),
        Column('name', 'Name', required=True, max_length=100, example='EXAMPLE Casual Leave',
               help='Leave type name, or the policy name (for example "Casual Leave 2025").'),
        Column('code', 'Leave code', max_length=20, example='EXAMPLE-CL', aliases=('leave_code',),
               help='Leave types only (required). Short unique code: CL, SL, EL. The same code updates that type.'),
        Column('leave_type', 'Leave type', lookup='leave_types', max_length=100, example='',
               help='Policies only (required). Code or name of the leave type, from this sheet or already saved.'),
        Column('description', 'Description', example='', help='Leave types only. Optional note.'),
        Column('is_paid', 'Paid', type='bool', example='Yes', help='Leave types only. Yes if the leave is paid. Blank keeps the current value (new = Yes).'),
        Column('requires_document', 'Needs document', type='bool', example='No',
               help='Leave types only. Yes if a supporting document (medical certificate) is needed.'),
        Column('min_days_notice', 'Minimum notice days', type='int', min_value=0, max_value=365, example='0',
               help='Leave types only. Days in advance the leave must be applied.'),
        Column('max_consecutive_days', 'Max consecutive days', type='int', min_value=1, max_value=365, example='',
               help='Leave types only. Longest stretch allowed at once. Blank keeps the current value.'),
        Column('applicable_gender', 'Applies to', type='choice', choices=('all', 'male', 'female'), example='all',
               choice_aliases={'everyone': 'all', 'both': 'all', 'men': 'male', 'women': 'female', 'm': 'male', 'f': 'female'},
               help='Leave types only. all, male or female (maternity / paternity leave).'),
        Column('color', 'Colour', max_length=7, example='#3B82F6', aliases=('colour',),
               help='Leave types only. Calendar colour as #RRGGBB.'),
        Column('is_applyable', 'Staff can apply', type='bool', example='Yes',
               help='Leave types only. No makes it a calendar-only type (such as Summer Break) that staff cannot apply for.'),
        Column('display_order', 'Order', type='int', min_value=0, max_value=100000, example='', help='Leave types only. Position in lists.'),
        Column('annual_quota', 'Yearly days', type='decimal', min_value=0, max_value=9999.9, example='12',
               aliases=('annual_quota', 'days_per_year'), help='Policies only (required for a new policy). Leave days per year.'),
        Column('accrual_type', 'Credited', type='choice', choices=ACCRUAL, example='yearly',
               choice_aliases={'year': 'yearly', 'month': 'monthly', 'quarter': 'quarterly'},
               help='Policies only. When days are credited: ' + ', '.join(ACCRUAL) + ' (new = yearly).'),
        Column('proration_method', 'Proration', type='choice', choices=PRORATIONS, example='monthly',
               help='Policies only. Quota of mid-year joiners: ' + ', '.join(PRORATIONS) + ' (new = monthly).'),
        Column('carryforward_type', 'Carry forward', type='choice', choices=CARRY, example='none',
               choice_aliases={'no': 'none', 'yes': 'full', 'cash': 'encashment'},
               help='Policies only. ' + ', '.join(CARRY) + ' (new = none).'),
        Column('max_carryforward_days', 'Carry forward cap', type='decimal', min_value=0, max_value=9999.9, example='',
               help='Policies only. Most days that can be carried to next year (for partial carry forward).'),
        Column('carryforward_expiry_months', 'Carry forward expiry (months)', type='int', min_value=1, max_value=120, example='',
               help='Policies only. Months after which carried leave lapses.'),
        Column('allow_encashment', 'Allow encashment', type='bool', example='No', help='Policies only.'),
        Column('min_balance_for_encashment', 'Min balance to encash', type='decimal', min_value=0, max_value=9999.9, example='',
               help='Policies only. Minimum balance before encashment is allowed.'),
        Column('max_encashment_days', 'Max days to encash', type='decimal', min_value=0, max_value=9999.9, example='',
               help='Policies only.'),
        Column('effective_from', 'Effective from', type='date', example='2025-01-01', aliases=('valid_from',),
               help='Policies only. First day the policy is valid. Blank = 1 January of this year for a new policy.'),
        Column('effective_to', 'Effective to', type='date', example='', aliases=('valid_to',),
               help='Policies only. Last day (blank = open ended).'),
        Column('designations', 'Applies to designations', max_length=500, lookup='designations', example='',
               help='Policies only. Designation names or codes separated by commas, or "all". Blank = all for a new policy, '
                    'unchanged for an existing one.'),
        Column('is_active', 'Active', type='bool', example='Yes',
               help='Leave types and policies. Blank keeps the existing value (new = Yes).'),
    )

    # ------------------------------------------------------------------ lookups
    def existing_count(self, organization):
        return (LeaveType.all_objects.filter(organization=organization).count()
                + LeavePolicy.objects.filter(leave_type__organization=organization).count())

    def lookup_values(self, organization):
        types = LeaveType.all_objects.filter(organization=organization).values_list('code', flat=True)
        desig = Designation.all_objects.filter(organization=organization, is_active=True).values_list('name', flat=True)
        return {'leave_types': list(types), 'designations': list(desig)}

    def natural_key_of(self, ctx, row):
        v = row.values
        if v['kind'] == 'leave_type':
            code = (v.get('code') or '').strip().lower()
            return ('leave_type', code) if code else None
        return ('leave_policy', (v.get('leave_type') or '').strip().lower(), v['name'].strip().lower())

    # ------------------------------------------------------------------ resolution
    def _db_type(self, ctx, text):
        qs = LeaveType.all_objects.filter(organization=ctx.organization)
        return qs.filter(code__iexact=text.strip()).first() or qs.filter(name__iexact=text.strip()).first()

    def _type_known(self, ctx, row, text):
        low = text.strip().lower()
        for r in ctx.sheets.get(self.key, []):
            if r.number >= row.number:
                break
            if r.errors or r.values.get('kind') != 'leave_type':
                continue
            if low in ((r.values.get('code') or '').lower(), r.values['name'].lower()):
                return True
        return self._db_type(ctx, text) is not None

    def _designations(self, ctx):
        def build():
            index = {}
            for d in Designation.all_objects.filter(organization=ctx.organization):
                index[d.name.strip().lower()] = d
                index.setdefault(d.code.strip().lower(), d)
            return index
        return ctx.memo('designations', build)

    def _staged_designations(self, ctx):
        """Names / codes of designations defined on the Departments and Designations sheet of THIS workbook
        (they do not exist yet while validating; they are created before this sheet is applied)."""
        def build():
            out = set()
            for r in ctx.rows('departments_designations'):
                if r.values.get('type') == 'designation':
                    out.add(r.values['name'].strip().lower())
                    if r.values.get('code'):
                        out.add(r.values['code'].strip().lower())
            return out
        return ctx.memo('staged_designations', build)

    def _wanted(self, ctx, row):
        """Designations a policy row applies to (None = not specified). Resolves names that were only staged in
        the same workbook at apply time, when the earlier sheet has been written."""
        wanted = row.scratch.get('designations')
        pending = row.scratch.get('pending_designations') or []
        if wanted is None or not pending:
            return wanted
        found = list(wanted)
        for n in pending:
            d = self._designations(ctx).get(n.lower())
            if d is None:
                raise RowError(f'Designation "{n}" does not exist (its row on the Departments and Designations sheet '
                               'may have failed).')
            found.append(d)
        row.scratch['designations'], row.scratch['pending_designations'] = found, []
        return found

    # ------------------------------------------------------------------ validation
    def validate_row(self, ctx, row):
        v = row.values
        ignored = POLICY_ONLY if v['kind'] == 'leave_type' else TYPE_ONLY
        if any(row.raw.get(c) for c in ignored):
            row.warn('kind', 'Some cells are not used for this kind of row and were ignored.')
        if v['kind'] == 'leave_type':
            self._validate_type(ctx, row)
        else:
            self._validate_policy(ctx, row)

    def _validate_type(self, ctx, row):
        v = row.values
        if not v.get('code'):
            row.error('code', 'Leave code is required for a leave type.')
            return
        if v.get('color') and not re.fullmatch(r'#[0-9A-Fa-f]{6}', v['color']):
            row.error('color', 'Use a colour like #3B82F6.')
        same_code = LeaveType.all_objects.filter(organization=ctx.organization, code__iexact=v['code']).first()
        same_name = LeaveType.all_objects.filter(organization=ctx.organization, name__iexact=v['name']).first()
        if same_name is not None and (same_code is None or same_name.pk != same_code.pk):
            row.error('name', f'Another leave type ({same_name.code}) already has the name "{v["name"]}".')
        if same_code is None and any(
                (r.values.get('kind') == 'leave_type' and r.number < row.number and not r.errors
                 and r.values['name'].lower() == v['name'].lower()) for r in ctx.sheets.get(self.key, [])):
            row.error('name', 'Another leave type in this sheet already has this name.')

    def _validate_policy(self, ctx, row):
        v = row.values
        if not v.get('leave_type'):
            row.error('leave_type', 'Leave type is required for a policy.')
            return
        if not self._type_known(ctx, row, v['leave_type']):
            row.error('leave_type', f'Leave type "{v["leave_type"]}" was not found. Add it as a leave_type row above '
                                    'the policy or fix the name.')
        existing = self._policy(ctx, row)
        if existing is None and v.get('annual_quota') is None:
            row.error('annual_quota', 'Yearly days is required for a new policy.')
        start = v.get('effective_from') or (existing.effective_from if existing else date(ctx.today.year, 1, 1))
        if v.get('effective_to') and v['effective_to'] < start:
            row.error('effective_to', 'Effective to cannot be before Effective from.')
        row.scratch['designations'] = None
        row.scratch['pending_designations'] = []
        names = _split(v.get('designations'))
        if names and [n.lower() for n in names] != ['all']:
            found = []
            for n in names:
                d = self._designations(ctx).get(n.lower())
                if d is None and n.lower() in self._staged_designations(ctx):
                    row.scratch['pending_designations'].append(n)   # defined in this workbook, created before us
                elif d is None:
                    row.error('designations', f'Designation "{n}" was not found. Add it first or fix the name; '
                                              'the policy is not imported so it does not apply to everyone by mistake.')
                else:
                    found.append(d)
            row.scratch['designations'] = found
        carry = v.get('carryforward_type') or (existing.carryforward_type if existing else 'none')
        if carry == 'none' and (v.get('max_carryforward_days') or v.get('carryforward_expiry_months')):
            row.warn('carryforward_type', 'Carry forward is "none", so the carry forward cap/expiry have no effect.')
        if carry == 'partial' and v.get('max_carryforward_days') is None and not (existing and existing.max_carryforward_days):
            row.warn('max_carryforward_days', 'Partial carry forward needs a cap in "Carry forward cap".')
        if v.get('annual_quota') is not None and v.get('max_carryforward_days') is not None \
                and v['max_carryforward_days'] > v['annual_quota'] * 3:
            row.warn('max_carryforward_days', 'The carry forward cap is much larger than the yearly days. Please check.')
        enc = v.get('allow_encashment')
        if enc is False and (v.get('min_balance_for_encashment') or v.get('max_encashment_days')):
            row.warn('allow_encashment', 'Encashment is off, so the encashment limits have no effect.')

    # ------------------------------------------------------------------ fields
    def _type_fields(self, row):
        v = row.values
        fields = {c: v[c] for c in ('description', 'is_paid', 'requires_document', 'min_days_notice',
                                    'max_consecutive_days', 'applicable_gender', 'is_applyable', 'display_order',
                                    'is_active') if v.get(c) is not None}
        if v.get('color'):
            fields['color'] = v['color'].upper()
        return fields

    def _policy_fields(self, row):
        v = row.values
        fields = {c: v[c] for c in ('accrual_type', 'proration_method', 'carryforward_type', 'carryforward_expiry_months',
                                    'allow_encashment', 'effective_from', 'effective_to', 'is_active') if v.get(c) is not None}
        for c in ('annual_quota', 'max_carryforward_days', 'min_balance_for_encashment', 'max_encashment_days'):
            if v.get(c) is not None:
                fields[c] = _q1(v[c])
        return fields

    def _type(self, ctx, row):
        return LeaveType.all_objects.filter(organization=ctx.organization, code__iexact=row.values['code']).first()

    def _policy(self, ctx, row):
        lt = self._db_type(ctx, row.values['leave_type'])
        if lt is None:
            return None
        return LeavePolicy.objects.filter(leave_type=lt, name__iexact=row.values['name'].strip()).first()

    def _desig_changed(self, obj, row):
        wanted = row.scratch.get('designations')
        v = row.values
        if wanted is not None:
            if row.scratch.get('pending_designations'):
                return True   # a designation that does not exist yet can never match the saved set
            return obj.applicable_to_all or set(obj.applicable_designations.values_list('pk', flat=True)) != {d.pk for d in wanted}
        if _split(v.get('designations')):    # explicit "all"
            return not obj.applicable_to_all
        return False

    # ------------------------------------------------------------------ plan / apply
    def plan_row(self, ctx, row):
        if row.values['kind'] == 'leave_type':
            obj, fields = self._type(ctx, row), self._type_fields(row)
            if row.values['name'] and obj is not None:
                fields['name'] = row.values['name']
            if obj is None:
                return 'create'
            return 'update' if any(getattr(obj, k) != val for k, val in fields.items()) else 'unchanged'
        obj, fields = self._policy(ctx, row), self._policy_fields(row)
        if obj is None:
            return 'create'
        changed = any(getattr(obj, k) != val for k, val in fields.items()) or self._desig_changed(obj, row)
        return 'update' if changed else 'unchanged'

    def apply_row(self, ctx, row):
        if row.values['kind'] == 'leave_type':
            return self._apply_type(ctx, row)
        return self._apply_policy(ctx, row)

    def _apply_type(self, ctx, row):
        obj, fields = self._type(ctx, row), self._type_fields(row)
        if obj is None:
            LeaveType.all_objects.create(organization=ctx.organization, name=row.values['name'],
                                         code=row.values['code'].strip(), **fields)
            return 'created'
        fields['name'] = row.values['name']
        changed = {k: val for k, val in fields.items() if getattr(obj, k) != val}
        if not changed:
            return 'unchanged'
        for k, val in changed.items():
            setattr(obj, k, val)
        obj.save()
        return 'updated'

    def _apply_policy(self, ctx, row):
        lt = self._db_type(ctx, row.values['leave_type'])
        if lt is None:
            raise RowError(f'Leave type "{row.values["leave_type"]}" does not exist (its row may have failed or is below this row).')
        fields = self._policy_fields(row)
        obj = LeavePolicy.objects.filter(leave_type=lt, name__iexact=row.values['name'].strip()).first()
        wanted = self._wanted(ctx, row)
        explicit_all = wanted is None and bool(_split(row.values.get('designations')))
        if obj is None:
            fields.setdefault('effective_from', date(ctx.today.year, 1, 1))
            obj = LeavePolicy(leave_type=lt, name=row.values['name'].strip(), **fields)
            if wanted:
                obj.applicable_to_all = False
            obj.save()
            if wanted:
                obj.applicable_designations.set(wanted)
            return 'created'
        changed = False
        for k, val in fields.items():
            if getattr(obj, k) != val:
                setattr(obj, k, val)
                changed = True
        if wanted is not None and self._desig_changed(obj, row):
            obj.applicable_to_all = False
            changed = True
        elif explicit_all and not obj.applicable_to_all:
            obj.applicable_to_all = True
            changed = True
        if changed:
            obj.save()
            if wanted is not None:
                obj.applicable_designations.set(wanted)
            return 'updated'
        return 'unchanged'


register(LeaveTypesPoliciesDataset())
