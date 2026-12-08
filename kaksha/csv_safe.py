"""One guard against spreadsheet formula injection for every CSV / Excel export.

A text cell is dangerous when Excel / Sheets / LibreOffice would read it as a formula. That is the case
when its first character (ignoring leading whitespace) is one of = + - @, or when it starts with a tab or a
carriage return. Such cells are neutralised by prefixing a single quote.

Real numbers (int / float / Decimal) are returned untouched, so a negative amount stays a negative number.
Strings are always quoted when they look like a formula, even "-5" or "+91" (a phone number): callers that
want a number must pass a number.
"""
import re
from decimal import Decimal

FORMULA_CHARS = ('=', '+', '-', '@')
_LEADING_WS = ' \t\r\n ﻿'


def is_dangerous(text):
    """True when a text cell would be interpreted as a formula."""
    if text[:1] in ('\t', '\r'):
        return True
    stripped = text.lstrip(_LEADING_WS)
    return stripped[:1] in FORMULA_CHARS


def safe_cell(value):
    """Cell value that is safe to write to CSV / XLSX. None -> ''. Numbers keep their type."""
    if value is None:
        return ''
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float, Decimal)):
        return value
    text = value if isinstance(value, str) else str(value)
    return "'" + text if is_dangerous(text) else text


def safe_row(values):
    return [safe_cell(v) for v in values]


_BAD_SHEET_CHARS = re.compile(r'[\\/*?:\[\]]')


def safe_sheet_title(title, default='Report'):
    """Excel worksheet name: none of \\ / * ? : [ ], at most 31 characters, never blank or quote-wrapped."""
    text = _BAD_SHEET_CHARS.sub('', str(title or ''))
    text = re.sub(r'\s+', ' ', text).strip().strip("'").strip()
    return text[:31].strip().strip("'").strip() or default
