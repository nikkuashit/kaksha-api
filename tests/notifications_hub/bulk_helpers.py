"""Build a school of N students with one portal guardian each using bulk inserts (fast, no password hashing)."""
import itertools
from datetime import date

from django.contrib.auth.models import User

from accounts.models import UserProfile
from academics.models import Parent, Student, StudentParent

_k = itertools.count(1)


def bulk_school(org, section, n, phone_base=9100000000):
    tag = next(_k)
    users = User.objects.bulk_create([User(username=f'bulk{tag}_{i}', password='!', is_active=True) for i in range(n)])
    profiles = UserProfile.objects.bulk_create([
        UserProfile(user=u, role='parent', organization=org, phone=str(phone_base + tag * 10000 + i))
        for i, u in enumerate(users)])
    parents = Parent.all_objects.bulk_create([
        Parent(organization=org, user_profile=p, first_name='Par', last_name=f'B{tag}_{i}', relation='mother',
               email=f'b{tag}_{i}@example.com', phone=str(phone_base + tag * 10000 + i), address_line1='x', city='c',
               state='s', postal_code='1', is_active=True) for i, p in enumerate(profiles)])
    students = Student.all_objects.bulk_create([
        Student(organization=org, current_section=section, academic_year=section.academic_year,
                admission_number=f'BULK{tag}-{i}', roll_number=str(i), first_name='Kid', last_name=f'K{i}',
                date_of_birth=date(2015, 1, 1), gender='male', address_line1='x', city='c', state='s',
                postal_code='1', admission_date=date(2020, 6, 1), status='active') for i in range(n)])
    StudentParent.objects.bulk_create([
        StudentParent(student=s, parent=p, is_primary=True, portal_access=True) for s, p in zip(students, parents)])
    return students, parents
