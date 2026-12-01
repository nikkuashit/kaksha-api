"""Parent library view shows the linked CHILD's issued books, never the parent's or another child's."""
from datetime import date, timedelta

import pytest

from library.models import Book, BookCopy, BookIssue
from tenants.models import School
from .acad_people_helpers import *  # noqa

pytestmark = pytest.mark.django_db
URL = '/academics/parent-dashboard/library/{}/'


def _shelf(org):
    school = School.objects.create(organization=org, name='S', email='s@example.com', phone='1',
                                   address_line1='x', city='c', state='s')
    book = Book.objects.create(organization=org, school=school, title='Child Book', author='Au',
                               total_copies=3, available_copies=3)
    copies = [BookCopy.objects.create(organization=org, school=school, book=book, accession_number=f'C{i}')
              for i in range(3)]
    return school, copies


def _issue(org, school, copy, borrower, days):
    return BookIssue.objects.create(organization=org, school=school, book_copy=copy, borrower=borrower,
                                    due_date=date.today() + timedelta(days=days))


def _student_with_login(org, make_client):
    login = make_client(org, 'student')
    stu = make_student(org)
    stu.user_profile = login.profile
    stu.save()
    return login, stu


def test_parent_sees_only_childs_issued_books(org_a, make_client):
    school, copies = _shelf(org_a)
    pc = make_client(org_a, 'parent')
    par = make_parent(org_a, profile=pc.profile)
    clogin, child = _student_with_login(org_a, make_client)
    link(child, par)
    _issue(org_a, school, copies[0], clogin.user, -2)          # child's, overdue
    _issue(org_a, school, copies[1], pc.user, 5)               # parent's own loan: must not show

    r = pc.get(URL.format(child.id))
    assert r.status_code == 200
    assert r.data['has_library_account'] is True
    assert len(r.data['results']) == 1
    row = r.data['results'][0]
    assert row['book_title'] == 'Child Book' and row['is_overdue'] is True


def test_other_parents_child_and_other_school_blocked(org_a, org_b, make_client):
    school, copies = _shelf(org_a)
    pc = make_client(org_a, 'parent')
    make_parent(org_a, profile=pc.profile)
    olog, other = _student_with_login(org_a, make_client)
    link(other, make_parent(org_a))
    _issue(org_a, school, copies[2], olog.user, 3)
    assert pc.get(URL.format(other.id)).status_code in (403, 404)

    foreign = make_student(org_b)
    assert pc.get(URL.format(foreign.id)).status_code in (403, 404)
