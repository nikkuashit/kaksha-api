"""Safe text for reportlab Paragraphs.

Paragraph() parses its text as a small XML-ish markup, so user-controlled text
(school names, header/footer/terms, remarks, student names) must be escaped or
a stray ``<b>`` / ``&`` raises ValueError and turns the PDF into a 500.
"""
from xml.sax.saxutils import escape


def safe_text(value):
    """Escape ``&``, ``<``, ``>`` of any value; None -> ''."""
    return escape('' if value is None else str(value))


def safe_para(value):
    """safe_text plus newlines rendered as line breaks."""
    return safe_text(value).replace('\r\n', '\n').replace('\n', '<br/>')


def markup_paragraph(text, style):
    """Paragraph from admin-authored markup (e.g. ``<b>``); falls back to plain text if it is malformed."""
    from reportlab.platypus import Paragraph
    try:
        return Paragraph(text, style)
    except Exception:
        return Paragraph(safe_para(text), style)
