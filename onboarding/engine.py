"""
Validation and chunked commit, independent of HTTP. Datasets plug in through ``registry``.

    validate(org, user, parsed)            -> Report   (no writes)
    commit_chunk(run, parsed, ...)         -> per-row outcomes for rows [offset, offset+limit)

Rows are processed per dataset in dependency order. Every row is applied in its own atomic block so a
bad row never blocks the others. Nothing is ever deleted.
"""
import logging
import re

from django.db import transaction

from . import registry
from .registry import ImportContext, Row, RowError, parse_value

logger = logging.getLogger(__name__)

_LEADING_FORMULA = re.compile(r'^[=@]+')


class DatasetReport:
    def __init__(self, dataset):
        self.dataset = dataset
        self.rows = []
        self.sheet_error = ''
        self.ignored_columns = []
        self.example_rows = 0

    def counts(self):
        rows = self.rows
        errors = sum(1 for r in rows if r.errors)
        return {
            'total': len(rows),
            'create': sum(1 for r in rows if not r.errors and r.action == 'create'),
            'update': sum(1 for r in rows if not r.errors and r.action == 'update'),
            'unchanged': sum(1 for r in rows if not r.errors and r.action == 'unchanged'),
            'errors': errors,
            'warnings': sum(1 for r in rows if r.warnings and not r.errors),
            'example_ignored': self.example_rows,
        }


class Report:
    def __init__(self):
        self.datasets = {}      # key -> DatasetReport (dependency order)
        self.ctx = None

    def order(self):
        return list(self.datasets)

    def totals(self):
        t = dict(total=0, create=0, update=0, unchanged=0, errors=0, warnings=0)
        for d in self.datasets.values():
            for k, v in d.counts().items():
                if k in t:
                    t[k] += v
        t['sheet_errors'] = sum(1 for d in self.datasets.values() if d.sheet_error)
        return t


def _generic_validate(ds, row):
    for col in ds.columns:
        text = row.raw.get(col.name, '')
        if col.type == 'text' and _LEADING_FORMULA.match(text):
            text = _LEADING_FORMULA.sub('', text).strip()
            row.raw[col.name] = text
            row.warn(col.name, 'A leading "=" or "@" was removed (spreadsheet formulas are not imported).')
        if not text:
            if col.required:
                row.error(col.name, f'{col.label} is required.')
            row.values[col.name] = None
            continue
        value, err = parse_value(col, text)
        if err:
            row.error(col.name, err)
        row.values[col.name] = value


def _validate_dataset(ds, ctx, parsed_sheet):
    report = DatasetReport(ds)
    report.sheet_error = parsed_sheet.error
    report.ignored_columns = parsed_sheet.ignored_columns
    report.example_rows = parsed_sheet.example_rows
    rows = [Row(ds.key, number, dict(raw)) for number, raw in parsed_sheet.rows]
    ctx.sheets[ds.key] = rows
    report.rows = rows
    if parsed_sheet.error:
        return report
    ds.prepare(ctx)
    seen = {}
    for row in rows:
        _generic_validate(ds, row)
        if not row.errors:
            try:
                key = ds.natural_key_of(ctx, row)
            except Exception:  # noqa: BLE001 - a dataset bug must not take the whole run down
                logger.exception('natural_key_of failed for %s', ds.key)
                key = None
            if key is not None:
                if key in seen:
                    row.error(ds.natural_key[0] if ds.natural_key else '',
                              f'Duplicate of row {seen[key]} in this sheet. Each item may appear only once; '
                              'the later row was not imported.')
                else:
                    seen[key] = row.number
        if not row.errors:
            _guarded(ds, 'validate_row', ctx, row)
        if not row.errors:
            try:
                action = ds.plan_row(ctx, row)
                if action not in registry.OUTCOME_PLAN:
                    raise ValueError(action)
                row.action = action
            except Exception:  # noqa: BLE001
                logger.exception('plan_row failed for %s row %s', ds.key, row.number)
                row.error('', 'This row could not be checked. Please review it.')
    return report


def _guarded(ds, method, ctx, row):
    try:
        getattr(ds, method)(ctx, row)
    except Exception:  # noqa: BLE001
        logger.exception('%s.%s failed on row %s', ds.key, method, row.number)
        row.error('', 'This row could not be checked. Please review it.')


def validate(organization, user, parsed, request=None, mode='validate'):
    ctx = ImportContext(organization, user, request, mode)
    report = Report()
    report.ctx = ctx
    for ds in registry.ordered(set(parsed.sheets)):
        report.datasets[ds.key] = _validate_dataset(ds, ctx, parsed.sheets[ds.key])
    return report


# ---------------------------------------------------------------------------- commit
def plan_list(report):
    """The ordered (dataset, row) work list: dataset by dataset, file order inside a sheet."""
    work = []
    for key, dreport in report.datasets.items():
        if dreport.sheet_error:
            continue
        work.extend((dreport.dataset, row) for row in dreport.rows)
    return work


def commit_chunk(report, offset, limit, valid_only):
    """Apply work[offset:offset+limit]. -> (entries, total). Entry: {sheet,row,status,message}.
    status: created | updated | unchanged | failed | skipped."""
    ctx = report.ctx
    ctx.mode = 'commit'
    work = plan_list(report)
    entries = []
    for ds, row in work[offset:offset + limit]:
        entry = {'sheet': ds.key, 'row': row.number}
        if row.errors:
            entry.update(status='skipped' if valid_only else 'failed',
                         message='; '.join(e['message'] for e in row.errors))
        else:
            ctx.forget()    # earlier rows of this run changed the database: no stale indexes
            try:
                with transaction.atomic():
                    outcome = ds.apply_row(ctx, row)
                if outcome not in registry.OUTCOME_APPLY:
                    raise ValueError(outcome)
                entry.update(status=outcome, message='')
            except RowError as exc:
                entry.update(status='failed', message=str(exc))
            except Exception:  # noqa: BLE001 - one bad row must never stop the run
                logger.exception('%s.apply_row failed on row %s', ds.key, row.number)
                entry.update(status='failed', message='Could not save this row (unexpected error).')
        entries.append(entry)
    return entries, len(work)
