"""Helpers to look inside generated PDFs."""
import base64
import re
import zlib


def content(pdf):
    """All page content streams, decoded."""
    out = b''
    for m in re.finditer(rb'stream\r?\n(.*?)endstream', pdf, re.S):
        raw = m.group(1).strip()
        try:
            if raw.endswith(b'~>'):
                raw = base64.a85decode(raw[:-2].replace(b'<~', b''))
            out += zlib.decompress(raw)
        except Exception:
            out += raw
    return out


def _fp(v):
    s = f'{v:.6f}'.rstrip('0').rstrip('.')
    return s[1:] if s.startswith('0.') else s


def rg(hex_value, op='rg'):
    """The operator reportlab writes to set a fill ('rg') / stroke ('RG') colour, e.g. b'.117647 .227451 .541176 rg'."""
    r, g, b = (int(hex_value[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return f'{_fp(r)} {_fp(g)} {_fp(b)} {op}'.encode()


def pages(pdf):
    return len(re.findall(rb'/Type /Page\b(?!s)', pdf))
