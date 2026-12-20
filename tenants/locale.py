"""A school's locale (country, time zone, language, currency, weekend). One place to read, validate and apply it.

Stored on tenants.Organization; per-country starting values come from kaksha/country_packs.py. Clients read it from
GET /tenants/branding/ (public, so even the login page formats correctly) and admins change it via /tenants/locale/.
"""
from zoneinfo import ZoneInfo, available_timezones

from rest_framework import serializers

from kaksha import country_packs, languages

FIELDS = ('country_code', 'timezone', 'default_language', 'currency', 'weekend_days')


def locale_payload(organization):
    """The locale block clients use. `direction` lets the UI mirror itself for right-to-left languages."""
    if organization is None:
        return None
    return {
        'country_code': organization.country_code,
        'timezone': organization.timezone,
        'language': organization.default_language,
        'direction': languages.direction(organization.default_language),
        'currency': organization.currency,
        'weekend_days': list(organization.weekend_days or []),
    }


def apply_country_defaults(organization, country_code):
    """Give a new school its country's starting values (country_code, timezone, language, currency, weekend)."""
    for field, value in country_packs.defaults_for(country_code).items():
        setattr(organization, field, value)


class LocaleSerializer(serializers.Serializer):
    """Validates a PATCH of the locale fields. `apply_country_defaults=true` re-seeds the other fields from the
    chosen country first; any field sent explicitly still wins."""
    country_code = serializers.CharField(max_length=2, required=False)
    timezone = serializers.CharField(max_length=64, required=False)
    default_language = serializers.CharField(max_length=10, required=False)
    currency = serializers.CharField(max_length=3, required=False)
    weekend_days = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=6), required=False, max_length=6)
    apply_country_defaults = serializers.BooleanField(required=False, default=False, write_only=True)

    def validate_country_code(self, value):
        code = country_packs.normalize_country(value)
        if not code:
            raise serializers.ValidationError('Unsupported country.')
        return code

    def validate_timezone(self, value):
        if value not in available_timezones():
            raise serializers.ValidationError('Unknown time zone (use an IANA name such as Asia/Dubai).')
        ZoneInfo(value)
        return value

    def validate_default_language(self, value):
        if not languages.is_supported(value):
            raise serializers.ValidationError(f"Language not available yet. Available: {', '.join(languages.SUPPORTED)}.")
        return languages.base_language(value)

    def validate_currency(self, value):
        code = value.strip().upper()
        if code not in country_packs.CURRENCIES:
            raise serializers.ValidationError(f"Unsupported currency. Available: {', '.join(sorted(country_packs.CURRENCIES))}.")
        return code

    def validate_weekend_days(self, value):
        days = sorted(set(value))
        if len(days) != len(value):
            raise serializers.ValidationError('Each day may appear once.')
        return days

    def save(self, organization):
        data = dict(self.validated_data)
        reseed = data.pop('apply_country_defaults', False)
        if reseed and 'country_code' in data:
            apply_country_defaults(organization, data['country_code'])
        for field, value in data.items():
            setattr(organization, field, value)
        organization.save(update_fields=[*FIELDS, 'updated_at'])
        return organization


def locale_options():
    """What a school admin can choose from, straight from the country packs and the language registry (no copy on clients)."""
    return {
        'countries': [{'code': code, **country_packs.defaults_for(code)} for code in country_packs.PACKS],
        'currencies': sorted(country_packs.CURRENCIES),
        'languages': list(languages.SUPPORTED),
    }
