"""School theme colour: strict validation and WCAG colour maths (pure, no Django/reportlab).

A school may pick one brand colour ('#RRGGBB'). It is used as a background for white or dark text
(header bands, table headers, buttons), so it must work with at least one of the two foregrounds.
"""
import re

HEX_RE = re.compile(r'^#[0-9a-fA-F]{6}\Z')   # \Z (not $): a trailing newline is not accepted

DEFAULT_THEME_HEX = '#1e3a8a'     # the brand navy used when a school has not chosen a colour
FOREGROUND_LIGHT = '#ffffff'
FOREGROUND_DARK = '#0f172a'

MIN_CONTRAST = 3.0                # WCAG large-text / UI minimum, colour vs its best foreground
MAX_LUMINANCE = 0.85              # lighter than this is "near white"
MIN_LUMINANCE = 0.01              # darker than this is "near pure black"

MSG_FORMAT = 'Theme colour must be a hex colour like #1e3a8a (# followed by 6 hexadecimal digits).'
MSG_TOO_LIGHT = 'This colour is too light for text on it. Pick a darker colour.'
MSG_TOO_DARK = 'This colour is too dark to tell apart from black. Pick a lighter colour.'
MSG_LOW_CONTRAST = 'This colour does not give readable text. Pick a colour with stronger contrast.'


class ThemeColorError(ValueError):
    """Raised with a user-facing message when a colour is not acceptable."""


def hex_to_rgb(value):
    """'#RRGGBB' -> (r, g, b) ints 0-255. Raises ThemeColorError when malformed."""
    if not isinstance(value, str) or not HEX_RE.match(value):
        raise ThemeColorError(MSG_FORMAT)
    return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)


def rgb_to_hex(rgb):
    return '#%02x%02x%02x' % tuple(max(0, min(255, int(round(v)))) for v in rgb)


def _channel(v):
    s = v / 255.0
    return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4


def relative_luminance(value):
    """WCAG 2.x relative luminance (0 black .. 1 white) of a '#RRGGBB' colour."""
    r, g, b = hex_to_rgb(value)
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast_ratio(a, b):
    """WCAG contrast ratio (1.0 .. 21.0) between two '#RRGGBB' colours."""
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return round((hi + 0.05) / (lo + 0.05), 4)


def best_foreground(value):
    """FOREGROUND_LIGHT or FOREGROUND_DARK, whichever contrasts more with `value`."""
    if contrast_ratio(value, FOREGROUND_LIGHT) >= contrast_ratio(value, FOREGROUND_DARK):
        return FOREGROUND_LIGHT
    return FOREGROUND_DARK


def theme_contrast(value):
    """Contrast ratio of `value` against its best foreground (rounded to 2 places)."""
    return round(contrast_ratio(value, best_foreground(value)), 2)


def tint(value, amount):
    """Mix with white: amount 0 -> the colour itself, 1 -> white."""
    amount = max(0.0, min(1.0, float(amount)))
    return rgb_to_hex(c + (255 - c) * amount for c in hex_to_rgb(value))


def shade(value, amount):
    """Mix with black: amount 0 -> the colour itself, 1 -> black."""
    amount = max(0.0, min(1.0, float(amount)))
    return rgb_to_hex(c * (1 - amount) for c in hex_to_rgb(value))


def ink_on_white(value):
    """The colour itself when it is readable as TEXT/lines on white paper, else a darker shade of it."""
    if contrast_ratio(value, '#ffffff') >= 4.5:
        return value
    for amount in (0.25, 0.4, 0.55, 0.7):
        darker = shade(value, amount)
        if contrast_ratio(darker, '#ffffff') >= 4.5:
            return darker
    return shade(value, 0.8)


def validate_theme_color(value):
    """Return the normalised (lowercase) colour, or None for a reset ('' / None / whitespace).

    Raises ThemeColorError with a clear message when the value is malformed, too light, too dark or
    does not contrast with either foreground.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ThemeColorError(MSG_FORMAT)
    if value.strip() == '':
        return None
    if not HEX_RE.match(value):          # no trimming: ' #fff' or '#abc' or '#1e3a8a\n' are malformed
        raise ThemeColorError(MSG_FORMAT)
    value = value.lower()
    lum = relative_luminance(value)
    if lum > MAX_LUMINANCE:
        raise ThemeColorError(MSG_TOO_LIGHT)
    if lum < MIN_LUMINANCE:
        raise ThemeColorError(MSG_TOO_DARK)
    if theme_contrast(value) < MIN_CONTRAST:
        raise ThemeColorError(MSG_LOW_CONTRAST)
    return value
