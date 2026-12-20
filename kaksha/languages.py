"""Language registry for the API: the one place that says which languages the product speaks.

Adding a language = add it to SUPPORTED here (plus its message texts). Everything that validates or
lists languages (school settings, user profile, country packs) reads this, so there is no second list.
"""
SUPPORTED = {
    'en': 'English',
    'hi': 'हिन्दी',
}
# On the roadmap (see the global plan); not offered until the texts and fonts exist.
PLANNED = ('ar', 'es', 'pt', 'fr', 'sw')
DEFAULT = 'en'
# Right-to-left languages (the web/PDF layers need this to mirror layouts).
RTL = frozenset({'ar', 'he', 'fa', 'ur'})


def base_language(code):
    """'pt-BR' / 'pt_br' -> 'pt'."""
    return (code or '').replace('_', '-').split('-')[0].lower()


def is_supported(code):
    return base_language(code) in SUPPORTED


def normalize(code, fallback=DEFAULT):
    base = base_language(code)
    return base if base in SUPPORTED else fallback


def direction(code):
    return 'rtl' if base_language(code) in RTL else 'ltr'


def from_accept_language(header, fallback=DEFAULT):
    """Best supported language from an Accept-Language header ('hi-IN,hi;q=0.9,en;q=0.8')."""
    if not header:
        return fallback
    ranked = []
    for part in header.split(','):
        piece = part.strip()
        if not piece:
            continue
        tag, _, q = piece.partition(';q=')
        try:
            weight = float(q) if q else 1.0
        except ValueError:
            weight = 0.0
        ranked.append((weight, tag))
    for _, tag in sorted(ranked, key=lambda x: -x[0]):
        if is_supported(tag):
            return base_language(tag)
    return fallback
