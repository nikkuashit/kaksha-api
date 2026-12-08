"""Excel / CSV template generation (openpyxl). Everything echoed into a sheet is formula-guarded."""
import io

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import registry
from .parsing import csv_text, export_cell

XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
EXAMPLE_ROW = 2
FIRST_DATA_ROW = 3
LAST_DATA_ROW = 1002            # validations / formats cover this many rows
LIST_LIMIT = 500                # dropdown entries per list

HEADER_FILL = PatternFill('solid', fgColor='1F4E78')
REQUIRED_FILL = PatternFill('solid', fgColor='9C2B2B')
EXAMPLE_FILL = PatternFill('solid', fgColor='E7E6E6')
EXAMPLE_FONT = Font(italic=True, color='7F7F7F')
YES_NO = ['Yes', 'No']


def header_text(col):
    return col.label + (' *' if col.required else '')


def csv_template(dataset):
    rows = [[header_text(c) for c in dataset.columns],
            [dataset.example_row().get(c.name, '') for c in dataset.columns]]
    return csv_text(rows).encode('utf-8-sig'), 'text/csv', f'kaksha_{dataset.key}_template.csv'


def _list_name(dataset, col):
    return f'{dataset.key}.{col.lookup or col.name}'


def _collect_lists(datasets, organization):
    """{list_name: [values]} for every dropdown source of the selected datasets."""
    lists = {'Yes/No': YES_NO}
    for ds in datasets:
        looked = ds.lookup_values(organization) if organization is not None else {}
        for col in ds.columns:
            if col.type == 'choice':
                lists[_list_name(ds, col)] = list(col.choices)
            elif col.lookup:
                values = [export_cell(v) for v in (looked.get(col.lookup) or []) if str(v).strip()]
                lists[_list_name(ds, col)] = sorted(set(values), key=str.lower)[:LIST_LIMIT]
    return lists


def _instructions(ws, datasets):
    ws.column_dimensions['A'].width = 28
    ws.column_dimensions['B'].width = 100
    ws.append(['Kaksha - school setup workbook'])
    ws['A1'].font = Font(bold=True, size=16)
    ws.append([])
    steps = [
        ('How to use', ''),
        ('1', 'Fill one sheet at a time, from left to right (the order below). Each sheet is one part of your school setup.'),
        ('2', 'Required columns have a red header and a * mark. Hover over a header to read what it expects.'),
        ('3', 'The grey row 2 is only an example. It is ignored when you upload, so you may leave it or overwrite it.'),
        ('4', 'Leave a sheet empty if you do not need it. Sheets you do not fill are simply skipped.'),
        ('5', 'Upload the file in Kaksha (Admin > Setup & data import). You see a check of every row BEFORE anything is saved.'),
        ('Rules', ''),
        ('Dates', 'Write dates as YYYY-MM-DD (for example 2025-04-01). Real Excel dates also work.'),
        ('Updates', 'A row whose key (shown below) already exists in Kaksha UPDATES that record. A new key creates a new record. '
                    'Uploading the same file twice changes nothing the second time.'),
        ('Nothing is deleted', 'Records that are in Kaksha but missing from your file are never deleted or changed.'),
        ('Mistakes', 'Rows with mistakes are listed with a plain explanation. You can import only the good rows, download the '
                     'error report, fix those rows and upload it again.'),
        ('Text columns', 'Do not start a text value with = or @ (it is removed). Keep leading zeros by formatting the cell as Text.'),
        ('Dropdowns', 'Many columns offer a dropdown. For names of classes, years etc. you may also type a value that is '
                      'defined in another sheet of this same workbook.'),
        ('', ''),
        ('Sheets (in this order)', ''),
    ]
    for a, b in steps:
        ws.append([a, b])
        if b == '' and a:
            ws.cell(ws.max_row, 1).font = Font(bold=True, size=12)
    for ds in datasets:
        key_cols = ', '.join(ds.column(n).label for n in ds.natural_key)
        needs = ', '.join(registry.get(d).label for d in ds.depends_on if registry.get(d)) or 'nothing'
        ws.append([ds.sheet_name, f'{ds.description}  Row key: {key_cols}.  Needs first: {needs}.'])
        ws.cell(ws.max_row, 1).font = Font(bold=True)
    for row in ws.iter_rows(min_row=3):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical='top')


def _dataset_sheet(wb, ds, list_refs):
    ws = wb.create_sheet(ds.sheet_name)
    example = ds.example_row()
    ws.append([header_text(c) for c in ds.columns])
    ws.append([export_cell(example.get(c.name, '')) for c in ds.columns])
    for idx, col in enumerate(ds.columns, start=1):
        letter = get_column_letter(idx)
        head = ws.cell(1, idx)
        head.font = Font(bold=True, color='FFFFFF')
        head.fill = REQUIRED_FILL if col.required else HEADER_FILL
        head.alignment = Alignment(wrap_text=True, vertical='center')
        note = col.help + (' Required.' if col.required else ' Optional.')
        if col.type == 'date':
            note += ' Format: YYYY-MM-DD.'
        head.comment = Comment(note, 'Kaksha', width=320, height=120)
        ws.column_dimensions[letter].width = max(16, min(36, len(col.label) + 8))
        cell = ws.cell(EXAMPLE_ROW, idx)
        cell.fill, cell.font = EXAMPLE_FILL, EXAMPLE_FONT
        number_format = {'date': 'yyyy-mm-dd', 'int': '0', 'decimal': '0.00'}.get(col.type, '@')
        for r in range(EXAMPLE_ROW, LAST_DATA_ROW + 1):
            ws.cell(r, idx).number_format = number_format
        rng = f'{letter}{FIRST_DATA_ROW}:{letter}{LAST_DATA_ROW}'
        if col.type == 'choice' or col.lookup or col.type == 'bool':
            source = 'Yes/No' if col.type == 'bool' else _list_name(ds, col)
            ref = list_refs.get(source)
            if ref:
                strict = col.type in ('choice', 'bool') and not col.choice_aliases
                dv = DataValidation(type='list', formula1=ref, allow_blank=True, showErrorMessage=True,
                                    errorStyle='stop' if strict else 'warning',
                                    errorTitle='Check this value',
                                    error='Pick a value from the list' + ('' if strict else ' (or type a new one)') + '.')
                ws.add_data_validation(dv)
                dv.add(rng)
        elif col.type == 'int':
            dv = DataValidation(type='whole', operator='between', formula1=str(col.min_value if col.min_value is not None else -1000000),
                                formula2=str(col.max_value if col.max_value is not None else 1000000), allow_blank=True,
                                showErrorMessage=True, errorTitle='Whole number', error='Enter a whole number.')
            ws.add_data_validation(dv)
            dv.add(rng)
    ws.freeze_panes = 'A3'
    ws.row_dimensions[1].height = 32
    return ws


def build_workbook(datasets, organization):
    """-> (bytes, content_type, filename). ``datasets``: Dataset instances in dependency order."""
    wb = Workbook()
    info = wb.active
    info.title = 'Instructions'
    _instructions(info, datasets)
    lists = _collect_lists(datasets, organization)
    lists_ws = wb.create_sheet('Lists')
    list_refs = {}
    for idx, (name, values) in enumerate(lists.items(), start=1):
        lists_ws.cell(1, idx, name)
        for r, v in enumerate(values, start=2):
            lists_ws.cell(r, idx, v)
        if values:
            letter = get_column_letter(idx)
            list_refs[name] = f"=Lists!${letter}$2:${letter}${len(values) + 1}"
    for ds in datasets:
        _dataset_sheet(wb, ds, list_refs)
    wb.move_sheet(lists_ws, offset=len(datasets))
    lists_ws.sheet_state = 'hidden'
    out = io.BytesIO()
    wb.save(out)
    name = 'kaksha_setup_workbook.xlsx' if len(datasets) != 1 else f'kaksha_{datasets[0].key}_template.xlsx'
    return out.getvalue(), XLSX_TYPE, name


def build_error_report(report_rows_by_dataset, organization=None):
    """Workbook with only the failed rows, in the template layout plus a final 'What to fix' column.
    ``report_rows_by_dataset``: [(Dataset, [{'row', 'data', 'messages': [str]}])]."""
    wb = Workbook()
    first = True
    for ds, rows in report_rows_by_dataset:
        if not rows:
            continue
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = ds.sheet_name
        headers = [header_text(c) for c in ds.columns] + ['What to fix', 'Row']
        ws.append(headers)
        for idx in range(1, len(headers) + 1):
            c = ws.cell(1, idx)
            c.font = Font(bold=True, color='FFFFFF')
            c.fill = REQUIRED_FILL if idx > len(ds.columns) else HEADER_FILL
            ws.column_dimensions[get_column_letter(idx)].width = 60 if idx == len(ds.columns) + 1 else 18
        for r in rows:
            ws.append([export_cell(r['data'].get(c.name, '')) for c in ds.columns] +
                      [export_cell(' | '.join(r['messages'])), r['row']])
            ws.cell(ws.max_row, len(ds.columns) + 1).alignment = Alignment(wrap_text=True, vertical='top')
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.number_format = '@'
        ws.freeze_panes = 'A2'
    if first:
        return None
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
