"""Country packs: the per-country DEFAULTS a new school starts with. Data, not code.

A school can change every value afterwards (tenants.Organization locale fields); the pack only saves typing and
keeps new countries from needing code changes. Weekend days use Python's weekday (Mon=0 ... Sun=6).
Values are sensible defaults to be confirmed with real schools per market (docs/GLOBAL_MARKETS.md).
"""
from . import languages

DEFAULT_COUNTRY = 'IN'

PACKS = {
    'IN': {'name': 'India', 'currency': 'INR', 'timezone': 'Asia/Kolkata', 'languages': ('en', 'hi'), 'weekend_days': (6,)},
    'AE': {'name': 'United Arab Emirates', 'currency': 'AED', 'timezone': 'Asia/Dubai', 'languages': ('en', 'ar'), 'weekend_days': (5, 6)},
    'NG': {'name': 'Nigeria', 'currency': 'NGN', 'timezone': 'Africa/Lagos', 'languages': ('en',), 'weekend_days': (5, 6)},
    'KE': {'name': 'Kenya', 'currency': 'KES', 'timezone': 'Africa/Nairobi', 'languages': ('en', 'sw'), 'weekend_days': (5, 6)},
    'BR': {'name': 'Brazil', 'currency': 'BRL', 'timezone': 'America/Sao_Paulo', 'languages': ('pt',), 'weekend_days': (5, 6)},
    'CO': {'name': 'Colombia', 'currency': 'COP', 'timezone': 'America/Bogota', 'languages': ('es',), 'weekend_days': (5, 6)},
    'SG': {'name': 'Singapore', 'currency': 'SGD', 'timezone': 'Asia/Singapore', 'languages': ('en',), 'weekend_days': (5, 6)},
    'US': {'name': 'United States', 'currency': 'USD', 'timezone': 'America/New_York', 'languages': ('en', 'es'), 'weekend_days': (5, 6)},
    'CA': {'name': 'Canada', 'currency': 'CAD', 'timezone': 'America/Toronto', 'languages': ('en', 'fr'), 'weekend_days': (5, 6)},
}

CURRENCIES = frozenset(p['currency'] for p in PACKS.values())
COUNTRY_CHOICES = [(code, p['name']) for code, p in PACKS.items()]


def normalize_country(code):
    code = (code or '').strip().upper()
    return code if code in PACKS else None


def country_from_name(name):
    """'India' -> 'IN' (for the older free-text Organization.country)."""
    wanted = (name or '').strip().lower()
    for code, pack in PACKS.items():
        if pack['name'].lower() == wanted:
            return code
    return None


def defaults_for(code):
    """Locale values a school in this country starts with. The language is the first of the country's languages that
    the product already supports (so a country whose language isn't built yet starts in English)."""
    pack = PACKS[normalize_country(code) or DEFAULT_COUNTRY]
    language = next((lng for lng in pack['languages'] if languages.is_supported(lng)), languages.DEFAULT)
    return {
        'country_code': normalize_country(code) or DEFAULT_COUNTRY,
        'timezone': pack['timezone'],
        'default_language': language,
        'currency': pack['currency'],
        'weekend_days': list(pack['weekend_days']),
    }
