"""Library bugs: API-LIB-F04/F05/F08/F11/F24 (+ role checks on writes)."""
from datetime import date, timedelta

import pytest

from library.models import Book, BookCategory, BookCopy, BookIssue, BookReservation
from tenants.models import School
from tests.bugfix.ops_a_helpers import restrict_plan

pytestmark = pytest.mark.django_db


def _results(response):
    data = response.json()
    return data['results'] if isinstance(data, dict) and 'results' in data else data


def _school(org):
    return School.objects.create(organization=org, name=f'{org.name} school', email='s@example.com',
                                 phone='1', address_line1='x', city='c', state='s')


class Shelf:
    def __init__(self, org, tag):
        self.org = org
        self.school = _school(org)
        self.category = BookCategory.objects.create(organization=org, school=self.school, name=f'{tag} cat')
        self.book = Book.objects.create(organization=org, school=self.school, category=self.category,
                                        title=f'{tag} book', author='x', total_copies=2, available_copies=2)
        self.copy = BookCopy.objects.create(organization=org, school=self.school, book=self.book,
                                            accession_number=f'{tag}-1')
        self.copy2 = BookCopy.objects.create(organization=org, school=self.school, book=self.book,
                                             accession_number=f'{tag}-2')


@pytest.fixture
def sa(org_a):
    return Shelf(org_a, 'A')


@pytest.fixture
def sb(org_b):
    return Shelf(org_b, 'B')


def _due(days=14):
    return (date.today() + timedelta(days=days)).isoformat()


# ----------------------------------------------------------------- API-LIB-F04 / F05
def test_library_lists_are_school_scoped_without_any_param(org_a, org_b, sa, sb, make_client):
    c = make_client(org_a, 'student')
    assert {b['title'] for b in _results(c.get('/library/books/'))} == {'A book'}
    assert {x['name'] for x in _results(c.get('/library/categories/'))} == {'A cat'}
    assert {x['accession_number'] for x in _results(c.get('/library/book-copies/'))} == {'A-1', 'A-2'}
    assert c.get(f'/library/books/{sb.book.id}/').status_code == 404


def test_spoofed_org_and_school_params_are_ignored(org_a, org_b, sa, sb, make_client):
    c = make_client(org_a, 'school_staff')
    for url in ('/library/books/', '/library/categories/', '/library/book-copies/', '/library/issues/',
                '/library/reservations/'):
        for param in (f'organization={org_b.id}', f'school={sb.school.id}'):
            r = c.get(f'{url}?{param}')
            assert r.status_code == 200
            assert 'B book' not in r.content.decode() and 'B cat' not in r.content.decode(), (url, param)
            assert 'B-1' not in r.content.decode(), (url, param)  # B's rows never come back
    stats = c.get(f'/library/stats/dashboard/?school={sb.school.id}').json()
    assert stats['total_books'] == 1  # school A's own, not B's


def test_stats_and_reports_only_count_own_school(org_a, org_b, sa, sb, make_client):
    staff = make_client(org_a, 'school_staff')
    borrower = make_client(org_b, 'student')
    BookIssue.objects.create(organization=org_b, school=sb.school, book_copy=sb.copy, borrower=borrower.user,
                             due_date=date.today() - timedelta(days=3))
    stats = staff.get('/library/stats/dashboard/').json()
    assert stats['active_issues'] == 0 and stats['overdue_issues'] == 0
    assert staff.get('/library/issues/overdue_list/').json() == []
    assert staff.get('/library/stats/circulation_report/').json()['total_issues'] == 0
    assert [b['title'] for b in staff.get('/library/stats/popular_books/').json()] == ['A book']


def test_create_takes_school_from_request_not_body(org_a, org_b, sa, sb, make_client):
    admin = make_client(org_a, 'school_admin')
    r = admin.post('/library/categories/', {'name': 'New', 'organization': str(org_b.id),
                                            'school': str(sb.school.id)}, format='json')
    assert r.status_code == 201, r.content
    cat = BookCategory.objects.get(pk=r.json()['id'])
    assert cat.organization_id == org_a.id and cat.school_id == sa.school.id
    # category / book of another school cannot be referenced
    r = admin.post('/library/books/', {'title': 't', 'author': 'a', 'category': str(sb.category.id)},
                   format='json')
    assert r.status_code == 400
    r = admin.post('/library/book-copies/', {'book': str(sb.book.id), 'accession_number': 'Z1'}, format='json')
    assert r.status_code == 400
    # the same accession number may exist in two schools
    r = admin.post('/library/book-copies/', {'book': str(sa.book.id), 'accession_number': 'B-1'}, format='json')
    assert r.status_code == 201, r.content


# ----------------------------------------------------------------- API-LIB-F08 double issue
def test_generic_post_cannot_issue_a_copy_twice(org_a, sa, make_client):
    staff = make_client(org_a, 'school_staff')
    s1, s2 = make_client(org_a, 'student'), make_client(org_a, 'student')
    body = {'book_copy': str(sa.copy.id), 'borrower': s1.user.id, 'due_date': _due()}
    first = staff.post('/library/issues/', body, format='json')
    assert first.status_code == 201, first.content
    sa.copy.refresh_from_db()
    sa.book.refresh_from_db()
    assert sa.copy.status == 'issued' and sa.book.available_copies == 1
    second = staff.post('/library/issues/', {**body, 'borrower': s2.user.id}, format='json')
    assert second.status_code == 400
    via_action = staff.post('/library/issues/issue_book/', {'book_copy_id': str(sa.copy.id),
                                                            'borrower_id': s2.user.id}, format='json')
    assert via_action.status_code == 400
    assert BookIssue.objects.filter(book_copy=sa.copy).count() == 1


def test_generic_post_cannot_forge_a_returned_or_paid_issue(org_a, sa, make_client):
    staff = make_client(org_a, 'school_staff')
    s1 = make_client(org_a, 'student')
    r = staff.post('/library/issues/', {'book_copy': str(sa.copy.id), 'borrower': s1.user.id, 'due_date': _due(),
                                        'returned_date': date.today().isoformat(), 'fine_paid': True},
                   format='json')
    assert r.status_code == 201
    issue = BookIssue.objects.get()
    assert issue.returned_date is None and issue.fine_paid is False and issue.issued_by_id == staff.user.id


# ----------------------------------------------------------------- API-LIB-F11 cross-school issue
def test_cannot_issue_another_schools_copy(org_a, org_b, sa, sb, make_client):
    staff = make_client(org_a, 'school_staff')
    b_student = make_client(org_b, 'student')
    a_student = make_client(org_a, 'student')
    r = staff.post('/library/issues/issue_book/', {'book_copy_id': str(sb.copy.id),
                                                   'borrower_id': b_student.user.id}, format='json')
    assert r.status_code == 404
    # own copy to another school's user: borrower not found
    r = staff.post('/library/issues/issue_book/', {'book_copy_id': str(sa.copy.id),
                                                   'borrower_id': b_student.user.id}, format='json')
    assert r.status_code == 404
    # generic POST with foreign copy / foreign borrower
    for copy, who in ((sb.copy, a_student), (sa.copy, b_student)):
        r = staff.post('/library/issues/', {'book_copy': str(copy.id), 'borrower': who.user.id, 'due_date': _due()},
                       format='json')
        assert r.status_code == 400
    assert BookIssue.objects.count() == 0
    sb.copy.refresh_from_db()
    assert sb.copy.status == 'available'


def test_cannot_return_or_see_another_schools_issue(org_a, org_b, sb, make_client):
    b_student = make_client(org_b, 'student')
    issue = BookIssue.objects.create(organization=org_b, school=sb.school, book_copy=sb.copy,
                                     borrower=b_student.user, due_date=date.today())
    staff = make_client(org_a, 'school_staff')
    assert staff.post(f'/library/issues/{issue.id}/return_book/', {}, format='json').status_code == 404
    assert staff.get(f'/library/issues/{issue.id}/').status_code == 404


# ----------------------------------------------------------------- API-LIB-F24 feature gate
def test_issue_and_reservation_endpoints_need_the_library_plan(org_a, sa, make_client):
    restrict_plan(org_a, hr=True)  # no 'library'
    staff = make_client(org_a, 'school_staff')
    student = make_client(org_a, 'student')
    assert staff.get('/library/issues/').status_code == 403
    assert staff.get('/library/issues/overdue_list/').status_code == 403
    assert student.get('/library/issues/my_issues/').status_code == 403
    assert student.get('/library/reservations/').status_code == 403
    assert student.post('/library/reservations/reserve_book/', {'book_id': str(sa.book.id)},
                        format='json').status_code == 403
    assert staff.get('/library/stats/dashboard/').status_code == 403


# ----------------------------------------------------------------- roles on writes
def test_non_staff_cannot_write(org_a, sa, make_client):
    for role in ('student', 'parent'):
        c = make_client(org_a, role)
        assert c.post('/library/categories/', {'name': 'x'}, format='json').status_code == 403
        assert c.post('/library/books/', {'title': 't', 'author': 'a'}, format='json').status_code == 403
        assert c.patch(f'/library/book-copies/{sa.copy.id}/', {'status': 'lost'}, format='json').status_code == 403
        assert c.post('/library/issues/', {'book_copy': str(sa.copy.id), 'borrower': c.user.id,
                                           'due_date': _due()}, format='json').status_code == 403
        assert c.post('/library/issues/issue_book/', {'book_copy_id': str(sa.copy.id),
                                                      'borrower_id': c.user.id}, format='json').status_code == 403
        assert c.get('/library/stats/dashboard/').status_code == 403
    sa.copy.refresh_from_db()
    assert sa.copy.status == 'available'


def test_members_only_see_their_own_issues_and_not_other_borrowers(org_a, sa, make_client):
    s1, s2 = make_client(org_a, 'student'), make_client(org_a, 'student')
    mine = BookIssue.objects.create(organization=org_a, school=sa.school, book_copy=sa.copy, borrower=s1.user,
                                    due_date=date.today() + timedelta(days=3))
    BookIssue.objects.create(organization=org_a, school=sa.school, book_copy=sa.copy2, borrower=s2.user,
                             due_date=date.today() + timedelta(days=3))
    BookCopy.objects.filter(pk__in=[sa.copy.pk, sa.copy2.pk]).update(status='issued')
    assert {i['id'] for i in _results(s1.get('/library/issues/'))} == {str(mine.id)}
    copies = _results(s1.get('/library/book-copies/'))
    assert all(c['current_borrower'] is None for c in copies)
    staff = make_client(org_a, 'school_staff')
    assert any(c['current_borrower'] for c in _results(staff.get('/library/book-copies/')))


def test_reservations_are_always_for_the_caller(org_a, sa, make_client):
    s1, s2 = make_client(org_a, 'student'), make_client(org_a, 'student')
    Book.objects.filter(pk=sa.book.pk).update(available_copies=0)
    r = s1.post('/library/reservations/', {'book': str(sa.book.id), 'user': s2.user.id, 'status': 'fulfilled'},
                format='json')
    assert r.status_code == 201, r.content
    res = BookReservation.objects.get()
    assert res.user_id == s1.user.id and res.status == 'pending'
    assert res.organization_id == org_a.id
    # not allowed to touch it as someone else, nor to edit reservations at all
    assert s2.get(f'/library/reservations/{res.id}/').status_code == 404
    assert s1.patch(f'/library/reservations/{res.id}/', {'status': 'fulfilled'}, format='json').status_code == 403
    assert s2.post(f'/library/reservations/{res.id}/cancel_reservation/').status_code == 404
