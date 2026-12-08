"""library_books: ISBN handling, create/update/unchanged, copies only increase, categories, tenancy, workbook flow."""
import pytest

from tenants.models import School
from library.models import Book, BookCategory, BookCopy
from onboarding.datasets.library_books import isbn_checksum_ok, normalize_isbn
from .helpers import YEAR_COLS
from .ds_helpers import BASE, commit_all, issues, run, sheet, sheets, upload

VALID13 = '978-0-306-40615-7'


def make_school(org):
    return School.objects.create(organization=org, name=f'{org.name} school', email='s@example.com', phone='1',
                                 address_line1='x', city='c', state='s')


@pytest.fixture
def admin(org_a, make_client):
    make_school(org_a)
    return make_client(org_a, 'school_admin')


def test_school_without_profile_is_a_row_error(org_a, make_client):
    r, _ = run(make_client(org_a, 'school_admin'), {'library_books': [row()]}, commit=False)
    assert counts(r)['errors'] == 1 and 'school profile' in issues(r, 'library_books')[0]['errors'][0]['message']


def book(org, **kw):
    return Book.objects.get(organization=org, **kw)


def row(**kw):
    return {'title': 'Wings of Fire', 'author': 'A. P. J. Abdul Kalam', **kw}


def counts(r):
    return r.data['datasets']['library_books']


def test_isbn_helpers():
    assert normalize_isbn(' 978-0 306-40615-7 ') == '9780306406157'
    assert normalize_isbn('0-8044-2957-x') == '080442957X'
    assert isbn_checksum_ok('9780306406157') and isbn_checksum_ok('080442957X')
    assert not isbn_checksum_ok('9780306406158') and not isbn_checksum_ok('12345')


def test_create_with_category_and_copies(admin, org_a):
    r, done = run(admin, {'library_books': [row(isbn=VALID13, publisher='UP', edition='1st', language='Hindi',
                                               category='Biography', publication_year='1999', total_pages='180',
                                               copies='3', description='d')]})
    assert counts(r)['create'] == 1 and done.data['commit']['summary']['library_books']['created'] == 1
    b = book(org_a, title='Wings of Fire')
    assert b.isbn == '9780306406157' and (b.total_copies, b.available_copies) == (3, 3)
    assert (b.publisher, b.edition, b.language, b.publication_year, b.total_pages, b.is_active) == (
        'UP', '1st', 'Hindi', 1999, 180, True)
    assert b.category.name == 'Biography' and b.category.school == org_a.school
    assert not BookCopy.objects.filter(organization=org_a).exists()   # same as the normal create path


def test_defaults_and_required_author(admin, org_a):
    r, _ = run(admin, {'library_books': [{'title': 'Plain'}, row(title='Ok')]}, valid_only=True)
    assert counts(r)['errors'] == 1
    assert issues(r, 'library_books')[0]['errors'][0]['column'] == 'author'
    b = book(org_a, title='Ok')
    assert (b.total_copies, b.language, b.is_active) == (1, 'English', True)
    assert not Book.objects.filter(organization=org_a, title='Plain').exists()


def test_idempotent_and_update(admin, org_a):
    data = {'library_books': [row(isbn=VALID13, category='Bio', copies='2', publisher='UP')]}
    run(admin, data)
    r, _ = run(admin, data, commit=False)
    assert counts(r)['unchanged'] == 1
    # same ISBN with hyphens in a different style, new publisher, blank cells keep the rest
    r, _ = run(admin, {'library_books': [{'title': 'Wings of Fire', 'isbn': '9780306406157', 'publisher': 'New'}]})
    assert counts(r)['update'] == 1
    b = book(org_a, title='Wings of Fire')
    assert (b.publisher, b.author, b.category.name, b.total_copies) == ('New', 'A. P. J. Abdul Kalam', 'Bio', 2)
    assert Book.objects.filter(organization=org_a).count() == 1
    assert BookCategory.objects.filter(organization=org_a).count() == 1


def test_stored_hyphenated_isbn_is_matched_and_kept(admin, org_a):
    Book.objects.create(organization=org_a, school=org_a.school, title='Old', author='X', isbn=VALID13)
    r, _ = run(admin, {'library_books': [{'title': 'Old', 'isbn': '9780306406157'}]}, commit=False)
    assert counts(r)['unchanged'] == 1


def test_title_author_key_case_insensitive_and_isbn_fill(admin, org_a):
    run(admin, {'library_books': [row()]})
    r, _ = run(admin, {'library_books': [row(title='WINGS OF FIRE', author='a. p. j. abdul kalam', isbn=VALID13)]})
    assert counts(r)['update'] == 1
    assert Book.objects.filter(organization=org_a).count() == 1
    assert book(org_a, title__iexact='wings of fire').isbn == '9780306406157'


def test_title_only_ambiguous_is_error(admin, org_a):
    run(admin, {'library_books': [row(author='A'), row(author='B')]})
    r, _ = run(admin, {'library_books': [{'title': 'Wings of Fire', 'publisher': 'P'}]}, commit=False)
    assert counts(r)['errors'] == 1 and 'author' in issues(r)[0]['errors'][0]['message'].lower()


def test_copies_only_increase(admin, org_a):
    run(admin, {'library_books': [row(copies='5')]})
    b = book(org_a, title='Wings of Fire')
    b.available_copies = 3        # two are out on loan
    b.save()
    r, _ = run(admin, {'library_books': [row(copies='2')]})
    assert counts(r)['unchanged'] == 1
    w = issues(r, 'library_books')[0]['warnings']
    assert w and w[0]['column'] == 'copies'
    b.refresh_from_db()
    assert (b.total_copies, b.available_copies) == (5, 3)
    r, _ = run(admin, {'library_books': [row(copies='8')]})
    assert counts(r)['update'] == 1
    b.refresh_from_db()
    assert (b.total_copies, b.available_copies) == (8, 6)
    run(admin, {'library_books': [row()]})   # blank copies keeps
    b.refresh_from_db()
    assert b.total_copies == 8


def test_isbn_normalised_and_checksum_is_warning_only(admin, org_a):
    r, _ = run(admin, {'library_books': [row(isbn='978 0306 406158'), row(title='B', isbn='0-8044-2957-x')]})
    assert counts(r)['errors'] == 0
    warn = [i for i in issues(r, 'library_books') if i['warnings']]
    assert len(warn) == 1 and warn[0]['row'] == 2 and warn[0]['warnings'][0]['column'] == 'isbn'
    assert book(org_a, title='Wings of Fire').isbn == '9780306406158'
    assert book(org_a, title='B').isbn == '080442957X'


def test_bad_row_does_not_block_and_duplicates(admin, org_a):
    rows = [row(isbn=VALID13), row(title='Other', isbn='978-0-306-40615-7'),   # same ISBN twice
            row(title='Dup', author='Z'), row(title='dup', author='z'),         # same title+author twice
            row(title='Bad', copies='0'), row(title='Good', author='G')]
    r, _ = run(admin, {'library_books': rows}, valid_only=True)
    bad = {i['row'] for i in issues(r, 'library_books') if i['errors']}
    assert bad == {3, 5, 6}
    titles = set(Book.objects.filter(organization=org_a).values_list('title', flat=True))
    assert titles == {'Wings of Fire', 'Dup', 'Good'}


def test_example_row_is_ignored(admin, org_a):
    from onboarding import registry
    example = registry.get('library_books').example_row()
    r = upload(admin, sheet('library_books', [example, row()]))
    assert r.data['totals']['create'] == 1 and r.data['totals']['errors'] == 0


def test_tenant_isolation(admin, org_a, org_b, make_client):
    make_school(org_b)
    run(make_client(org_b, 'school_admin'), {'library_books': [row(isbn=VALID13, category='Bio', copies='4')]})
    r, _ = run(admin, {'library_books': [row(isbn=VALID13, category='Bio', copies='1')]})
    assert counts(r)['create'] == 1
    assert (book(org_a, isbn='9780306406157').total_copies, book(org_b, isbn='9780306406157').total_copies) == (1, 4)
    assert BookCategory.objects.filter(name='Bio').count() == 2


def test_multi_sheet_workbook_through_api(admin, org_a):
    data = sheets(library_books=[row(isbn=VALID13, copies='2'), row(title='Atlas', author='Q', category='Geo')])
    data['Academic Years'] = (YEAR_COLS, [['2025-26', '2025-04-01', '2026-03-31', 'Yes', 'active']])
    data['Subjects'] = (['Subject code *', 'Subject name *', 'Classes', 'Description', 'Active'],
                        [['MATH', 'Mathematics', '', '', 'Yes']])
    r = upload(admin, data)
    assert r.status_code == 201 and r.data['totals']['errors'] == 0 and r.data['totals']['create'] == 4
    done = commit_all(admin, r.data['id'])
    assert done.data['commit']['summary']['library_books']['created'] == 2
    assert Book.objects.filter(organization=org_a).count() == 2
    ds = admin.get(BASE + 'datasets/').data
    entry = [d for d in (ds['datasets'] if isinstance(ds, dict) else ds) if d['key'] == 'library_books'][0]
    assert entry['existing_count'] == 2
    r2 = upload(admin, data)
    assert r2.data['totals']['create'] == 0 and r2.data['totals']['update'] == 0 and r2.data['totals']['unchanged'] == 4
