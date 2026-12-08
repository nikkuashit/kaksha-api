import io
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook

BASE = '/onboarding/'
YEAR_COLS = ['Academic year *', 'Start date *', 'End date *', 'Is current', 'Status']
CLASS_COLS = ['Academic year', 'Class *', 'Class number', 'Section *', 'Class teacher', 'Room number', 'Room layout']
SUBJECT_COLS = ['Subject code *', 'Subject name *', 'Classes', 'Description', 'Active']
HOLIDAY_COLS = ['Holiday name *', 'Date *', 'End date', 'Type', 'Optional holiday', 'Applies to departments',
                'Academic year', 'Description']


def workbook(sheets):
    """sheets: {sheet title: (header list, [rows])}"""
    wb = Workbook()
    wb.remove(wb.active)
    for title, (header, rows) in sheets.items():
        ws = wb.create_sheet(title)
        ws.append(header)
        for r in rows:
            ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def xlsx_upload(sheets, name='setup.xlsx'):
    return SimpleUploadedFile(name, workbook(sheets))


def csv_upload(text, name='data.csv'):
    return SimpleUploadedFile(name, text.encode(), content_type='text/csv')


def full_sheets():
    return {
        'Academic Years': (YEAR_COLS, [['2025-26', '2025-04-01', '2026-03-31', 'Yes', 'active']]),
        'Classes and Sections': (CLASS_COLS, [
            ['2025-26', 'Class 5', '', 'A', '', '101', ''],
            ['2025-26', 'Class 5', '', 'B', '', '', ''],
            ['2025-26', 'Class 6', '', 'A', '', '', '']]),
        'Subjects': (SUBJECT_COLS, [['MATH', 'Mathematics', 'Class 5, Class 6', '', 'Yes'],
                                    ['ENG', 'English', '', '', '']]),
        'Holidays': (HOLIDAY_COLS, [['Diwali', '2025-10-20', '2025-10-22', 'religious', '', '', '2025-26', ''],
                                    ['Founders Day', '2025-12-01', '', 'school', '', '', '', '']]),
    }


def upload(client, sheets=None, **extra):
    return client.post(BASE + 'runs/', {'file': xlsx_upload(sheets or full_sheets()), **extra}, format='multipart')


def commit_all(client, run_id, **extra):
    """Run the chunk loop to the end. Returns the last response."""
    offset, last = 0, None
    for _ in range(100):
        last = client.post(f'{BASE}runs/{run_id}/commit/', {'limit': 2, **extra}, format='json')
        assert last.status_code == 200, last.data
        if last.data['done']:
            return last
        offset = last.data['next_offset']
    raise AssertionError('commit never finished')
