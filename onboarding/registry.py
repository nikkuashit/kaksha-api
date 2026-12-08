"""
Dataset registry: the single extension point of the onboarding import.

A *dataset* is one sheet of the onboarding workbook (e.g. ``academic_year``). To add one, write
``onboarding/datasets/<key>.py`` with a ``Dataset`` subclass, call ``register(MyDataset())`` at the
bottom of the module and add one import line to ``onboarding/datasets/__init__.py``. See
``onboarding/README.md`` for the step-by-step recipe.

The framework (parsing, template workbook, validation loop, chunked commit, error report, API) never
needs to change when a dataset is added. It drives every dataset through this contract:

    columns            declarative: name, label, required, type, choices, max_length, example...
    natural_key        column names identifying a row (create vs update, duplicate detection)
    lookup_values(org) dropdown sources (current values from the school's database)
    existing_count(org)
    prepare(ctx)       optional, once per validation run
    validate_row(ctx, row)   domain checks. Generic checks (required, type, choice, length,
                             duplicate natural key) have ALREADY run. Report with row.error/row.warn.
    plan_row(ctx, row) -> 'create' | 'update' | 'unchanged'   read-only dry run
    apply_row(ctx, row) -> 'created' | 'updated' | 'unchanged'   writes; raise RowError to fail a row
"""
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

COLUMN_TYPES = ('text', 'int', 'decimal', 'date', 'bool', 'choice')

# Keys planned for the whole onboarding feature (so depends_on may name datasets that are not built yet).
PLANNED_KEYS = (
    'academic_year', 'classes_sections', 'subjects', 'rooms', 'departments_designations', 'staff',
    'students', 'parents', 'exam_types_grading', 'fee_heads', 'fee_structures', 'holidays',
    'leave_types_policies',
)

OUTCOME_PLAN = ('create', 'update', 'unchanged')
OUTCOME_APPLY = ('created', 'updated', 'unchanged')

_BOOL_TRUE = {'yes', 'y', 'true', 't', '1', 'haan', 'ha'}
_BOOL_FALSE = {'no', 'n', 'false', 'f', '0', 'nahi', 'nahin'}


class RowError(Exception):
    """Raised from apply_row: this row could not be saved. The message is shown to the admin
    (plain language, no internals). Other rows are unaffected."""


class RegistryError(Exception):
    """A dataset breaks the contract (raised at registration, i.e. at import time)."""


@dataclass(frozen=True)
class Column:
    name: str                       # canonical header, snake_case, unique within the dataset
    label: str                      # friendly header shown in the template ("Academic year name")
    required: bool = False
    type: str = 'text'              # text | int | decimal | date | bool | choice
    choices: tuple = ()             # canonical values for type 'choice'
    choice_aliases: dict = field(default_factory=dict)   # {'public': 'national'} (lower-case keys)
    help: str = ''                  # header comment + Instructions sheet
    example: str = ''               # value in the template's grey example row
    max_length: int = None          # text / choice length limit
    aliases: tuple = ()             # extra accepted header spellings
    lookup: str = ''                # name of a list from Dataset.lookup_values(): becomes a dropdown (not strict)
    min_value: int = None           # int / decimal; for date: the lowest accepted YEAR (default 1990)
    max_value: int = None           # for date: the highest accepted YEAR (default 2100)

    def header_keys(self):
        return {norm_header(self.name), norm_header(self.label), *(norm_header(a) for a in self.aliases)}


def norm_header(text):
    text = str(text or '').strip().lower().rstrip('*').strip()
    text = re.sub(r"[\s\-./']+", '_', text)
    text = re.sub(r'[^a-z0-9_]', '', text)
    return re.sub(r'_+', '_', text).strip('_')


class Row:
    """One data row of a sheet, as seen by validate_row / plan_row / apply_row."""

    def __init__(self, sheet, number, raw):
        self.sheet = sheet          # dataset key
        self.number = number        # spreadsheet row number (what the admin sees)
        self.raw = raw              # {column: cleaned text}
        self.values = {}            # {column: typed value} (date, int, Decimal, bool, canonical choice, str; None = blank)
        self.errors = []            # [{'column', 'message'}]
        self.warnings = []
        self.action = None          # 'create' | 'update' | 'unchanged' once planned
        self.scratch = {}           # free space for a dataset to pass resolved objects from validate to apply

    def error(self, column, message):
        self.errors.append({'column': column or '', 'message': message})

    def warn(self, column, message):
        self.warnings.append({'column': column or '', 'message': message})

    def has_error(self, column=None):
        return any(column is None or e['column'] == column for e in self.errors)

    def get(self, column, default=None):
        value = self.values.get(column)
        return default if value is None else value

    def public(self):
        return {'sheet': self.sheet, 'row': self.number, 'action': 'error' if self.errors else (self.action or ''),
                'errors': self.errors, 'warnings': self.warnings, 'data': self.raw}


class ImportContext:
    """What a dataset may use while validating/applying. Never share one between requests."""

    def __init__(self, organization, user=None, request=None, mode='validate'):
        self.organization = organization
        self.school = organization          # School is 1:1 with Organization today
        self.user = user
        self.request = request
        self.mode = mode                    # 'validate' | 'commit'
        self.sheets = {}                    # dataset key -> [Row] for the sheets present in THIS upload
        self._memo = {}
        self.extras = {}                    # name -> {'filename', 'columns', 'rows'}: downloadable results (see add_extra)
        today = date.today()
        self.today = today

    @property
    def profile(self):
        return getattr(self.user, 'profile', None) if self.user else None

    def has_sheet(self, key):
        return bool(self.sheets.get(key))

    def rows(self, key, valid_only=True):
        """Rows of another sheet in the same upload (validated earlier: dependency order). By default only
        rows without errors, so a row never silently depends on a row that will not be imported."""
        rows = self.sheets.get(key, [])
        return [r for r in rows if not r.errors] if valid_only else list(rows)

    def add_extra(self, name, filename, columns, rows=()):
        """Hand a downloadable artefact to the client with the commit response, e.g. generated logins.
        ``rows`` are dicts keyed by ``columns``. Returned once per chunk (``extras`` in the commit response, never
        stored), so the client concatenates chunks. Plaintext secrets belong here and nowhere else."""
        bucket = self.extras.setdefault(name, {'filename': filename, 'columns': list(columns), 'rows': []})
        bucket['rows'].extend(rows)
        return bucket

    def memo(self, key, factory):
        """Compute an index once per run (e.g. all grades of the school) and reuse it for every row."""
        if key not in self._memo:
            self._memo[key] = factory()
        return self._memo[key]

    def forget(self, key=None):
        """Drop memoised indexes (a dataset that writes rows which later rows look up calls this)."""
        if key is None:
            self._memo.clear()
        else:
            self._memo.pop(key, None)


class Dataset:
    """Base class. Subclass, fill the class attributes, implement the four methods, ``register()`` an instance."""

    key = ''                  # unique machine key, snake_case: also the API id
    label = ''                # "Academic years"
    description = ''          # one sentence for the admin: what this sheet is
    feeds = ''                # "Admissions, attendance, reports": what the data powers
    sheet_name = ''           # Excel sheet title (<= 31 chars, no []:*?/\)
    order = 100               # tiebreak; dependency order always wins
    depends_on = ()           # hard dependencies: rows reference these; status shows "needs X first"
    soft_depends_on = ()      # ordering only (this sheet works without them)
    columns = ()              # tuple[Column]
    natural_key = ()          # column names
    module_link = ''          # web path of the module page, shown after import ('/admin/classes')
    max_rows = 2000

    # ------------------------------------------------------------------ declarative helpers
    def column(self, name):
        for c in self.columns:
            if c.name == name:
                return c
        raise KeyError(name)

    def example_row(self):
        return {c.name: c.example for c in self.columns}

    # ------------------------------------------------------------------ contract
    def lookup_values(self, organization):
        """{list_name: [values]} offered as dropdowns. Column.lookup names a list. Tenant-scoped!"""
        return {}

    def existing_count(self, organization):
        raise NotImplementedError

    def prepare(self, ctx):
        """Optional: called once before the first row of a validation or commit run."""

    def natural_key_of(self, ctx, row):
        """Hashable identity used to catch duplicates inside the file (later row gets the error).
        Default: the lower-cased natural-key cells. Return None to skip the check."""
        key = tuple(str(row.values.get(c) if row.values.get(c) is not None else '').strip().lower()
                    for c in self.natural_key)
        return key if any(key) else None

    def validate_row(self, ctx, row):
        """Domain validation. Generic checks already ran; row.values holds typed values. No writes."""

    def plan_row(self, ctx, row):
        """-> 'create' | 'update' | 'unchanged'. Read-only dry run of apply_row for a row without errors."""
        raise NotImplementedError

    def apply_row(self, ctx, row):
        """Write the row (the engine wraps it in its own atomic block). -> 'created' | 'updated' | 'unchanged'.
        Must be idempotent, must never delete anything, raise RowError(message) to fail only this row."""
        raise NotImplementedError


# ---------------------------------------------------------------------------- registry
_REGISTRY = {}


def validate_contract(ds):
    """Static checks run at registration and by the generic contract test."""
    problems = []
    if not re.fullmatch(r'[a-z][a-z0-9_]*', ds.key or ''):
        problems.append('key must be snake_case')
    if not ds.label or not ds.description:
        problems.append('label and description are required')
    if not ds.sheet_name or len(ds.sheet_name) > 31 or re.search(r'[\[\]:*?/\\]', ds.sheet_name):
        problems.append('sheet_name must be 1-31 characters without []:*?/\\')
    names = [c.name for c in ds.columns]
    if not names:
        problems.append('no columns')
    if len(set(names)) != len(names):
        problems.append('duplicate column names')
    headers = {}
    for c in ds.columns:
        if c.type not in COLUMN_TYPES:
            problems.append(f'{c.name}: bad type {c.type}')
        if c.type == 'choice' and not c.choices:
            problems.append(f'{c.name}: choice column without choices')
        if not c.label or not c.help:
            problems.append(f'{c.name}: label and help are required')
        for h in c.header_keys():
            if headers.setdefault(h, c.name) != c.name:
                problems.append(f'{c.name}: header "{h}" clashes with {headers[h]}')
        if c.required and c.example == '':
            problems.append(f'{c.name}: required column needs an example')
    if not ds.natural_key or any(n not in names for n in ds.natural_key):
        problems.append('natural_key must name existing columns')
    for dep in (*ds.depends_on, *ds.soft_depends_on):
        if dep not in PLANNED_KEYS and dep not in _REGISTRY:
            problems.append(f'unknown dependency {dep}')
    for method in ('existing_count', 'plan_row', 'apply_row'):
        if getattr(type(ds), method) is getattr(Dataset, method):
            problems.append(f'{method} is not implemented')
    return problems


def register(dataset):
    """Register a Dataset instance (a class is instantiated). Raises RegistryError on a contract breach."""
    ds = dataset() if isinstance(dataset, type) else dataset
    if ds.key in _REGISTRY:
        raise RegistryError(f'dataset "{ds.key}" is already registered')
    problems = validate_contract(ds)
    if problems:
        raise RegistryError(f'dataset "{ds.key}": ' + '; '.join(problems))
    _REGISTRY[ds.key] = ds
    return ds


def get(key):
    return _REGISTRY.get(key)


def all_datasets():
    """Every registered dataset in dependency order."""
    return ordered(None)


def ordered(keys=None):
    """Registered datasets (restricted to ``keys`` if given) sorted so dependencies come first; ties by
    ``order`` then key. Dependencies on unregistered datasets are ignored."""
    selected = {k: d for k, d in _REGISTRY.items() if keys is None or k in keys}
    result, done = [], set()

    def deps(d):
        return [x for x in (*d.depends_on, *d.soft_depends_on) if x in selected]

    pending = sorted(selected.values(), key=lambda d: (d.order, d.key))
    guard = 0
    while pending and guard < 1000:
        guard += 1
        for d in pending:
            if all(x in done for x in deps(d)):
                result.append(d)
                done.add(d.key)
                pending.remove(d)
                break
        else:   # cycle: fall back to declared order rather than looping forever
            result.extend(pending)
            break
    return result


# ---------------------------------------------------------------------------- value parsing
_DATE_HINT = 'Use YYYY-MM-DD, for example 2025-04-01.'


def parse_value(column, text):
    """-> (value, error message or None). ``text`` is already cleaned/stripped. Blank -> (None, None)."""
    from academics.student_import import parse_date
    if text == '':
        return None, None
    t = column.type
    if t == 'text':
        if column.max_length and len(text) > column.max_length:
            return None, f'Too long (maximum {column.max_length} characters).'
        return text, None
    if t == 'int':
        if not re.fullmatch(r'[+-]?\d+(\.0+)?', text):
            return None, 'Must be a whole number (for example 25).'
        value = int(float(text)) if '.' in text else int(text)
        if column.min_value is not None and value < column.min_value:
            return None, f'Must be at least {column.min_value}.'
        if column.max_value is not None and value > column.max_value:
            return None, f'Must be at most {column.max_value}.'
        return value, None
    if t == 'decimal':
        try:
            value = Decimal(text.replace(',', ''))
        except InvalidOperation:
            return None, 'Must be a number (for example 1500.50).'
        if not value.is_finite():
            return None, 'Must be a number.'
        if column.min_value is not None and value < column.min_value:
            return None, f'Must be at least {column.min_value}.'
        if column.max_value is not None and value > column.max_value:
            return None, f'Must be at most {column.max_value}.'
        return value, None
    if t == 'date':
        value = parse_date(text)
        low = int(column.min_value) if column.min_value is not None else 1990     # for dates min/max are years
        high = int(column.max_value) if column.max_value is not None else 2100
        if value is None or not (low <= value.year <= high):
            return None, f'Date not understood. {_DATE_HINT}'
        return value, None
    if t == 'bool':
        low = text.lower()
        if low in _BOOL_TRUE:
            return True, None
        if low in _BOOL_FALSE:
            return False, None
        return None, 'Use Yes or No.'
    if t == 'choice':
        low = text.lower()
        for choice in column.choices:
            if low == choice.lower():
                return choice, None
        if low in column.choice_aliases:
            return column.choice_aliases[low], None
        return None, 'Choose one of: ' + ', '.join(column.choices) + '.'
    return None, 'Unsupported column type.'


def diff_fields(obj, values):
    """Helper for plan/apply: {field: new} for the fields whose value differs on ``obj``."""
    return {k: v for k, v in values.items() if getattr(obj, k) != v}
