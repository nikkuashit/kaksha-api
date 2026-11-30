import itertools
from datetime import date, time

from academics.models import Parent, Student, StudentParent

_n = itertools.count(1)


def make_student(org, **kw):
    n = next(_n)
    data = dict(
        organization=org, admission_number=f'ADM{n:05d}', first_name='Stu', last_name=f'D{n}',
        date_of_birth=date(2015, 1, 1), gender='male', address_line1='x', city='c', state='s',
        postal_code='1', admission_date=date(2020, 4, 1), status='active',
    )
    data.update(kw)
    return Student.all_objects.create(**data)


def link_parent(client, org, *students):
    n = next(_n)
    parent = Parent.all_objects.create(
        organization=org, user_profile=client.profile, first_name='P', last_name=f'Q{n}', relation='father',
        email=f'p{n}@example.com', phone='9999999999', address_line1='x', city='c', state='s', postal_code='1',
    )
    for s in students:
        StudentParent.objects.create(student=s, parent=parent)
    return parent
