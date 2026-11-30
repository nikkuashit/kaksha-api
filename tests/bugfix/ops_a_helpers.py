import itertools
from datetime import date, timedelta

from hr.models import Department, Designation, EmployeeProfile, Holiday, LeaveType
from tenants.models import Organization

_n = itertools.count(1)


def make_employee(org, user=None, *, department=None, designation=None, code=None, **kw):
    """An EmployeeProfile in `org` (creates a user when none is given)."""
    from django.contrib.auth import get_user_model
    n = next(_n)
    if user is None:
        user = get_user_model().objects.create_user(username=f'emp{n}-{org.slug}', password='x', email=f'e{n}@x.com')
    data = dict(
        organization=org, user=user, employee_code=code or f'E{n:04d}',
        joining_date=date(2020, 1, 1), department=department, designation=designation,
    )
    data.update(kw)
    # A staff-role profile already got an EmployeeProfile from the signal: reuse it.
    user_obj = data.pop('user')
    return EmployeeProfile.all_objects.update_or_create(user=user_obj, defaults=data)[0]


def make_department(org, name=None, code=None):
    n = next(_n)
    return Department.all_objects.create(organization=org, name=name or f'Dept {n}', code=code or f'D{n}')


def make_designation(org, can_approve_leave=False, name=None, code=None):
    n = next(_n)
    return Designation.all_objects.create(
        organization=org, name=name or f'Desig {n}', code=code or f'G{n}', can_approve_leave=can_approve_leave,
    )


def make_holiday(org, name='Holi', day=None):
    return Holiday.all_objects.create(organization=org, name=name, date=day or date.today() + timedelta(days=3))


def make_leave_type(org, name=None, code=None):
    n = next(_n)
    return LeaveType.all_objects.create(organization=org, name=name or f'Leave {n}', code=code or f'L{n}')


def restrict_plan(org, **features):
    """Give `org` a plan whose feature flags are `features` (everything else off)."""
    from tenants.models import Subscription, SubscriptionPlan
    n = next(_n)
    plan = SubscriptionPlan.objects.create(name=f'basic{n}', slug=f'basic{n}', price=0, features=features)
    return Subscription.objects.create(
        organization=org, plan=plan, start_date=date.today(), end_date=date.today() + timedelta(days=30),
    )
