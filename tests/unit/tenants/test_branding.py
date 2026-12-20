"""
Tenant resolution from the Host header under TENANT_BASE_DOMAIN, and the
public /tenants/branding/ endpoint used by login pages.
"""
import pytest
from rest_framework.test import APIClient

from academics.models import SchoolSettings
from tenants.branding import get_school_name, get_school_display_name
from tenants.middleware import _resolve_slug_from_host
from tenants.models import Organization

BASE = 'kaksha.curiositydesk.com'


@pytest.fixture
def org(db):
    return Organization.objects.create(
        name='Springfield High', slug='springfield', email='s@example.com', city='Korba',
    )


class TestResolveSlugFromHost:
    @pytest.fixture(autouse=True)
    def _base_domain(self, settings):
        settings.TENANT_BASE_DOMAIN = BASE

    @pytest.mark.parametrize('host,expected', [
        (f'springfield.{BASE}', 'springfield'),
        (f'springfield.{BASE}:443', 'springfield'),
        (f'SPRINGFIELD.{BASE}', 'springfield'),
        (BASE, None),                 # bare product domain: no tenant
        (f'api.{BASE}', None),        # reserved subdomain
        (f'www.{BASE}', None),
        ('localhost:8000', None),
        ('127.0.0.1', None),
    ])
    def test_base_domain_hosts(self, db, host, expected):
        assert _resolve_slug_from_host(host) == expected

    def test_unrelated_three_label_host_is_not_a_tenant(self, db):
        # Regression: previously any a.b.c host used its first label as slug.
        assert _resolve_slug_from_host('www.example.com') is None

    def test_custom_domain_maps_to_organization(self, org):
        org.domain = 'portal.springfield.edu'
        org.save()
        assert _resolve_slug_from_host('portal.springfield.edu') == 'springfield'


@pytest.mark.django_db
class TestSchoolName:
    def test_falls_back_to_organization_name(self, org):
        assert get_school_name(org) == 'Springfield High'

    def test_prefers_school_settings_name(self, org):
        SchoolSettings.all_objects.create(organization=org, school_name='Springfield High School')
        assert get_school_name(org) == 'Springfield High School'

    def test_school_settings_defaults_to_organization_name(self, org):
        settings_obj = SchoolSettings.all_objects.create(organization=org)
        assert settings_obj.school_name == 'Springfield High'

    def test_no_organization_uses_product_name(self):
        assert get_school_name(None) == 'Kaksha'

    def test_display_name_includes_city(self, org):
        assert get_school_display_name(org) == 'Springfield High, Korba'


@pytest.mark.django_db
class TestBrandingEndpoint:
    def test_returns_resolved_tenant_without_auth(self, org):
        response = APIClient().get('/tenants/branding/', HTTP_X_ORG_SLUG='springfield')
        assert response.status_code == 200
        assert response.data['product_name'] == 'Kaksha'
        assert response.data['organization'] == {
            'slug': 'springfield', 'name': 'Springfield High', 'location': 'Korba',
            'logo_url': None, 'cover_url': None,   # additive identity fields (tenants/IDENTITY_ASSETS.md)
            'theme_color': None, 'theme_foreground': '#ffffff',
            'locale': {'country_code': 'IN', 'timezone': 'Asia/Kolkata', 'language': 'en', 'direction': 'ltr',
                       'currency': 'INR', 'weekend_days': [6]},   # school locale (tenants/locale.py)
        }

    def test_no_tenant_returns_null_organization(self, settings):
        settings.DEBUG = False  # disable the dev-only fallback tenant
        response = APIClient().get('/tenants/branding/')
        assert response.status_code == 200
        assert response.data['organization'] is None
