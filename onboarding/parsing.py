"""
Reading an uploaded workbook / CSV into per-dataset raw rows. Never trusts the file.

Reuses the proven guards of the student import (size, zip-bomb, CSV encoding sniffing, cell cleaning).
Output is plain text per cell; typing and validation happen later in ``engine``.
"""
import csv
import io
import re

from academics import student_import as si
from academics.student_import import ImportFileError, clean_text

from . import registry
from .registry import norm_header

MAX_FILE_BYTES = si.MAX_FILE_BYTES
MAX_ROWS_PER_SHEET = si.MAX_ROWS            # 2000
MAX_TOTAL_ROWS = 10000
MAX_SCANNED_ROWS = si.MAX_SCANNED_ROWS
MAX_COLUMNS = si.MAX_COLUMNS
MAX_SHEETS = 40

SILENT_COLUMNS = {'what_to_fix', 'row', 'row_number', 'sheet'}      # added by our own error report
IGNORED_SHEETS = {'instructions', 'lists', 'readme', 'help'}


class ParsedSheet:
    def __init__(self, dataset):
        self.dataset = dataset
        self.rows = []              # [(row_number, {column: text})]  (example row already removed)
        self.ignored_columns = []
        self.example_rows = 0
        self.error = ''             # sheet-level problem (missing required columns): sheet is skipped


class ParsedUpload:
    def __init__(self, file_type):
        self.file_type = file_type
        self.sheets = {}            # dataset key -> ParsedSheet (only sheets that hold data or an error)
        self.warnings = []          # file-level notes ("sheet X was ignored")

    @property
    def total_rows(self):
        return sum(len(s.rows) for s in self.sheets.values())


def _is_example(dataset, values, present):
    """The untouched template example row: every cell equals the example (blank cells must be blank)."""
    example = dataset.example_row()
    for col in (c for c in dataset.columns if c.name in present):
        expected = clean_text(example.get(col.name, '')).lower()
        if values.get(col.name, '').strip().lower() != expected:
            return False
    return True


def _read_sheet(dataset, source):
    """``source`` yields lists of cells. Returns a ParsedSheet (never raises for content problems)."""
    sheet = ParsedSheet(dataset)
    header_map = None
    scanned = 0
    by_header = {}
    for col in dataset.columns:
        for h in col.header_keys():
            by_header.setdefault(h, col.name)
    for number, cells in enumerate(source, start=1):
        scanned += 1
        if scanned > MAX_SCANNED_ROWS:
            raise ImportFileError(f'The "{dataset.sheet_name}" sheet has too many rows (limit {dataset.max_rows} per sheet).',
                                  code='too_many_rows')
        if header_map is None:
            if not any(clean_text(c) for c in cells):
                continue
            header_map = {}
            for idx, cell in enumerate(cells):
                raw = clean_text(cell)
                if not raw:
                    continue
                target = by_header.get(norm_header(raw))
                if target and target not in header_map.values():
                    header_map[idx] = target
                elif norm_header(raw) not in SILENT_COLUMNS:
                    sheet.ignored_columns.append(raw[:60])
            missing = [c.label for c in dataset.columns if c.required and c.name not in header_map.values()]
            if missing:
                sheet.error = ('Missing required column(s): ' + ', '.join(missing) +
                               '. Download the template to see the expected headers.')
                return sheet
            continue
        values = {col: clean_text(cells[idx]) if idx < len(cells) else '' for idx, col in header_map.items()}
        if not any(values.values()):
            continue
        for col in dataset.columns:
            values.setdefault(col.name, '')
        if _is_example(dataset, values, set(header_map.values())):
            sheet.example_rows += 1
            continue
        sheet.rows.append((number, values))
        if len(sheet.rows) > dataset.max_rows:
            raise ImportFileError(f'The "{dataset.sheet_name}" sheet has more than {dataset.max_rows} rows. Split it into smaller files.',
                                  code='too_many_rows')
    if header_map is None:
        sheet.error = 'The sheet has no header row.'
    return sheet


def _xlsx_workbook(data):
    si._check_zip(data)
    from openpyxl import load_workbook
    try:
        return load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ImportFileError('Could not read the Excel file. Make sure it is a valid .xlsx workbook.')


def _sheet_cells(ws):
    try:
        for row in ws.iter_rows(values_only=True, max_col=MAX_COLUMNS):
            yield list(row)
    except ImportFileError:
        raise
    except Exception:
        raise ImportFileError('Could not read the Excel file. Make sure it is a valid .xlsx workbook.')


def _match_dataset(sheet_title):
    wanted = norm_header(sheet_title)
    for ds in registry.all_datasets():
        if wanted in (norm_header(ds.sheet_name), ds.key):
            return ds
    return None


def detect_csv_dataset(data):
    """Pick the dataset whose required columns are all present in the CSV header (most matches wins)."""
    first = []
    for row in si._csv_rows(data):
        if any(clean_text(c) for c in row):
            first = [norm_header(clean_text(c)) for c in row]
            break
    best, best_score = None, 0
    for ds in registry.all_datasets():
        headers = {h for c in ds.columns for h in c.header_keys()}
        required_ok = all(c.header_keys() & set(first) for c in ds.columns if c.required)
        score = sum(1 for h in first if h in headers)
        if required_ok and score > best_score:
            best, best_score = ds, score
    return best


def parse_upload(filename, data, dataset_key=None):
    """-> ParsedUpload. Raises ImportFileError when the file itself is unusable."""
    if len(data) > MAX_FILE_BYTES:
        raise ImportFileError('File is larger than 5 MB.', status=413, code='file_too_large')
    if not data:
        raise ImportFileError('The file is empty.')
    file_type = si.detect_file_type(filename, data)
    parsed = ParsedUpload(file_type)

    if file_type == 'csv':
        ds = registry.get(dataset_key) if dataset_key else detect_csv_dataset(data)
        if dataset_key and ds is None:
            raise ImportFileError('Unknown dataset.', code='unknown_dataset')
        if ds is None:
            raise ImportFileError('Could not tell which dataset this CSV is for. Download the CSV template of one '
                                  'dataset, or choose the dataset before uploading.', code='unknown_dataset')
        parsed.sheets[ds.key] = _read_sheet(ds, si._csv_rows(data))
    else:
        wb = _xlsx_workbook(data)
        try:
            titles = wb.sheetnames
            if len(titles) > MAX_SHEETS:
                raise ImportFileError('This workbook has too many sheets.')
            for title in titles:
                if title.strip().lower() in IGNORED_SHEETS:
                    continue
                ds = _match_dataset(title)
                if ds is None:
                    parsed.warnings.append(f'Sheet "{title[:40]}" is not one of the onboarding sheets and was ignored.')
                    continue
                if ds.key in parsed.sheets:
                    parsed.warnings.append(f'Sheet "{title[:40]}" repeats a dataset and was ignored.')
                    continue
                parsed.sheets[ds.key] = _read_sheet(ds, _sheet_cells(wb[title]))
        finally:
            wb.close()
        if dataset_key and dataset_key not in parsed.sheets:
            raise ImportFileError('The workbook has no sheet for this dataset.', code='no_rows')

    if parsed.total_rows > MAX_TOTAL_ROWS:
        raise ImportFileError(f'The file has more than {MAX_TOTAL_ROWS} rows in total. Split it into smaller files.',
                              code='too_many_rows')
    # sheets that carry nothing (only header/example) are simply "not in this upload"
    for key in [k for k, s in parsed.sheets.items() if not s.rows and not s.error]:
        del parsed.sheets[key]
    if not parsed.sheets:
        raise ImportFileError('The file has no data rows to import. Fill in at least one row (the grey example row is '
                              'ignored).', code='no_rows')
    return parsed


# ---------------------------------------------------------------------------- export helpers
_NUMBER = re.compile(r'[+-]?\d+(\.\d+)?')


def export_cell(value):
    """Formula-injection guard for every value we echo into a spreadsheet or CSV."""
    text = '' if value is None else str(value)
    if _NUMBER.fullmatch(text):
        return text
    return text.lstrip(si._FORMULA_PREFIX)


def csv_text(rows):
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator='\r\n')
    for row in rows:
        writer.writerow([export_cell(c) for c in row])
    return buf.getvalue()
