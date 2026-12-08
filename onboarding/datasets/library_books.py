"""Library catalogue: one row per book title. Natural key: ISBN when present, else (title, author).

Model limits (see README): ``Book`` has no subject, price or shelf/location field, so the sheet has none of these columns.
The normal create path (``BookViewSet``) only stores ``total_copies`` / ``available_copies`` on the book: no ``BookCopy``
rows and no accession numbers are generated, so neither does this import. Stock only ever goes UP to the requested number.
"""
import re

from library.models import Book, BookCategory

from ..registry import Column, Dataset, RowError, register

_NOISE = re.compile(r'[\s\-]')


def normalize_isbn(text):
    """Strip spaces and hyphens, upper-case (a trailing x of an ISBN-10 becomes X)."""
    return _NOISE.sub('', text or '').upper()


def isbn_checksum_ok(isbn):
    """True when ``isbn`` (already normalised) is a valid ISBN-10 or ISBN-13."""
    if len(isbn) == 13 and isbn.isdigit():
        total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(isbn[:12]))
        return (10 - total % 10) % 10 == int(isbn[12])
    if len(isbn) == 10 and re.fullmatch(r'\d{9}[\dX]', isbn):
        total = sum((10 - i) * int(d) for i, d in enumerate(isbn[:9]))
        total += 10 if isbn[9] == 'X' else int(isbn[9])
        return total % 11 == 0
    return False


def _clean(text):
    return re.sub(r'\s+', ' ', text or '').strip()


class LibraryBooksDataset(Dataset):
    key = 'library_books'
    label = 'Library books'
    description = 'Your library catalogue: one row per book title, with the number of copies you own.'
    feeds = 'Library catalogue, book issue and return, reservations'
    sheet_name = 'Library Books'
    order = 90
    natural_key = ('isbn', 'title', 'author')
    module_link = '/admin/library'
    columns = (
        Column('title', 'Book title', required=True, max_length=255, example='EXAMPLE Wings of Fire',
               help='Title of the book. With the author it identifies the book when there is no ISBN.'),
        Column('author', 'Author(s)', max_length=255, example='A. P. J. Abdul Kalam', aliases=('author', 'authors'),
               help='Author name(s), separate several with commas. Required for a new book.'),
        Column('isbn', 'ISBN', max_length=40, example='', aliases=('isbn_13', 'isbn_10'),
               help='Optional. Hyphens and spaces are removed. The same ISBN updates that book. A wrong check digit '
                    'gives a warning only.'),
        Column('publisher', 'Publisher', max_length=255, example='Universities Press',
               help='Optional publisher.'),
        Column('edition', 'Edition', max_length=50, example='1st', help='Optional, for example 2nd.'),
        Column('language', 'Language', max_length=50, example='English',
               help='Language of the book. Blank keeps the current value (new books: English).'),
        Column('category', 'Category', max_length=100, lookup='categories', example='Biography',
               aliases=('book_category',),
               help='Optional. Created in the library when it does not exist yet.'),
        Column('publication_year', 'Publication year', type='int', min_value=1400, max_value=2100, example='1999',
               aliases=('year',), help='Optional four-digit year.'),
        Column('total_pages', 'Pages', type='int', min_value=1, max_value=100000, example='180',
               aliases=('pages', 'total_pages'), help='Optional number of pages.'),
        Column('copies', 'Number of copies', type='int', min_value=1, max_value=100000, example='3',
               aliases=('number_of_copies', 'total_copies', 'quantity'),
               help='Copies the library owns (1 or more, new books default to 1). For an existing book stock is only '
                    'raised to this number, never lowered.'),
        Column('description', 'Description', example='', help='Optional short description.'),
        Column('is_active', 'Active', type='bool', example='Yes',
               help='Yes or No. Blank keeps the existing value (new books are active).'),
    )

    # ------------------------------------------------------------------ contract helpers
    def existing_count(self, organization):
        return Book.objects.filter(organization=organization).count()

    def lookup_values(self, organization):
        return {'categories': list(BookCategory.objects.filter(organization=organization, is_active=True)
                                   .values_list('name', flat=True))}

    def _isbn(self, row):
        return normalize_isbn(row.values.get('isbn'))

    def natural_key_of(self, ctx, row):
        isbn = self._isbn(row)
        if isbn:
            return ('isbn', isbn)
        title = _clean(row.values.get('title')).lower()
        return ('title', title, _clean(row.values.get('author')).lower()) if title else None

    # ------------------------------------------------------------------ lookup
    def _books(self, ctx):
        return Book.objects.filter(organization=ctx.organization)

    def _find(self, ctx, row):
        """-> (book or None, error message or None). Reads the database (never memoised)."""
        v = row.values
        isbn = self._isbn(row)
        title, author = _clean(v.get('title')), _clean(v.get('author'))
        if isbn:
            pattern = r'^[ -]*' + r'[ -]*'.join(re.escape(ch) for ch in isbn) + r'[ -]*$'
            hits = list(self._books(ctx).filter(isbn__iregex=pattern)[:2])
            if hits:
                return hits[0], None
            # a book of the same title/author catalogued without an ISBN gets the ISBN instead of a duplicate
            if author:
                same = list(self._books(ctx).filter(title__iexact=title, author__iexact=author, isbn='')[:2])
                if len(same) == 1:
                    return same[0], None
            return None, None
        qs = self._books(ctx).filter(title__iexact=title)
        if author:
            qs = qs.filter(author__iexact=author)
        hits = list(qs[:2])
        if len(hits) > 1:
            return None, f'Several books are called "{title}". Add the author or the ISBN to say which one.'
        return (hits[0] if hits else None), None

    def _category(self, ctx, name):
        return BookCategory.objects.filter(organization=ctx.organization, name__iexact=name).first()

    # ------------------------------------------------------------------ validation
    def validate_row(self, ctx, row):
        v = row.values
        if getattr(ctx.organization, 'school', None) is None:
            row.error('title', 'This school has no school profile yet, so books cannot be added.')
            return
        for c in ('title', 'author', 'publisher', 'edition', 'language', 'category'):
            if v.get(c) is not None:
                v[c] = _clean(v[c])
        isbn = self._isbn(row)
        if isbn:
            if len(isbn) > 17:
                row.error('isbn', 'ISBN is too long (maximum 17 characters).')
            elif not isbn_checksum_ok(isbn):
                row.warn('isbn', 'This does not look like a valid ISBN-10 or ISBN-13 (check digit does not match). '
                                 'It was imported as written.')
        book, problem = self._find(ctx, row)
        if problem:
            row.error('title', problem)
            return
        if book is None and not v.get('author'):
            row.error('author', 'Author is required for a new book.')
        copies = v.get('copies')
        if book is not None and copies is not None and copies < book.total_copies:
            row.warn('copies', f'The library already has {book.total_copies} copies; stock is never lowered, '
                               f'so {copies} was ignored.')
        row.scratch['isbn'] = isbn

    # ------------------------------------------------------------------ fields
    def _fields(self, ctx, row, book):
        """Column values the admin filled that differ from ``book`` (all of them when book is None)."""
        v = row.values
        fields = {'title': v['title']}
        for c in ('author', 'publisher', 'edition', 'language', 'description', 'publication_year',
                  'total_pages', 'is_active'):
            if v.get(c) is not None:
                fields[c] = v[c]
        isbn = row.scratch.get('isbn') or self._isbn(row)
        if isbn and not (book is not None and normalize_isbn(book.isbn) == isbn):
            fields['isbn'] = isbn
        if book is None:
            return fields
        return {k: val for k, val in fields.items() if getattr(book, k) != val}

    def _category_change(self, ctx, row, book):
        """True when the row names a category the book is not in yet."""
        name = row.values.get('category')
        if not name:
            return False
        cat = self._category(ctx, name)
        return book is None or cat is None or book.category_id != cat.id

    def _copies_raise(self, row, book):
        copies = row.values.get('copies')
        return max(0, copies - book.total_copies) if copies is not None else 0

    # ------------------------------------------------------------------ plan / apply
    def plan_row(self, ctx, row):
        book, _ = self._find(ctx, row)
        if book is None:
            return 'create'
        if self._fields(ctx, row, book) or self._category_change(ctx, row, book) or self._copies_raise(row, book):
            return 'update'
        return 'unchanged'

    def apply_row(self, ctx, row):
        book, problem = self._find(ctx, row)
        if problem:
            raise RowError(problem)
        school = getattr(ctx.organization, 'school', None)
        if school is None:
            raise RowError('This school has no school profile yet, so books cannot be added.')
        category = None
        name = row.values.get('category')
        if name:
            category = self._category(ctx, name)
            if category is None:
                category = BookCategory.objects.create(organization=ctx.organization, school=school, name=name)
        if book is None:
            fields = self._fields(ctx, row, None)
            if not fields.get('author'):
                raise RowError('Author is required for a new book.')
            copies = row.values.get('copies') or 1
            Book.objects.create(organization=ctx.organization, school=school, category=category,
                                total_copies=copies, available_copies=copies, **fields)
            return 'created'
        fields = self._fields(ctx, row, book)
        changed = bool(fields)
        for k, val in fields.items():
            setattr(book, k, val)
        if category is not None and book.category_id != category.id:
            book.category = category
            changed = True
        raise_by = self._copies_raise(row, book)
        if raise_by:
            book.total_copies += raise_by
            book.available_copies += raise_by
            changed = True
        if not changed:
            return 'unchanged'
        book.save()
        return 'updated'


register(LibraryBooksDataset())
