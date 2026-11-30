"""
Product + tenant branding helpers.

Kaksha is the product; each Organization (tenant) is a school with its own
display name. Anything user-facing that needs "the school's name" (login
page, certificate PDFs, verification responses, payment receipts) should go
through these helpers instead of hardcoding a school.

Name resolution order: SchoolSettings.school_name (editable by the school
admin) -> Organization.name -> PRODUCT_NAME.
"""
from django.conf import settings

PRODUCT_NAME = getattr(settings, 'PRODUCT_NAME', 'Kaksha')


def _school_settings_for(organization):
    if organization is None:
        return None
    from academics.models import SchoolSettings
    return SchoolSettings.all_objects.filter(organization=organization).first()


def get_school_name(organization) -> str:
    school_settings = _school_settings_for(organization)
    if school_settings and school_settings.school_name:
        return school_settings.school_name
    if organization is not None and organization.name:
        return organization.name
    return PRODUCT_NAME


def get_school_location(organization) -> str:
    """'City, State' for the organization, or '' if unknown."""
    if organization is None:
        return ''
    return ', '.join(part for part in (organization.city, organization.state) if part)


def get_school_display_name(organization) -> str:
    """Name plus city, e.g. 'Springfield High, Korba' (used on certificates)."""
    name = get_school_name(organization)
    city = getattr(organization, 'city', '') if organization is not None else ''
    return f'{name}, {city}' if city and city not in name else name


def student_email_domain() -> str:
    return f"student.{settings.TENANT_BASE_DOMAIN}"
