"""School locale (country, time zone, language, currency, weekend): defaults, public branding block, admin edit."""
import pytest

from kaksha import country_packs, languages
from tenants.locale import LocaleSerializer, apply_country_defaults, locale_payload

pytestmark = pytest.mark.django_db
LOCALE = '/tenants/locale/'


# ------------------------------------------------------------------ packs and registry


def test_every_pack_is_complete_and_uses_a_real_time_zone():
    from zoneinfo import ZoneInfo
    for code, pack in country_packs.PACKS.items():
        d = country_packs.defaults_for(code)
        assert d['country_code'] == code and len(d['currency']) == 3 and d['weekend_days']
        ZoneInfo(d['timezone'])
        assert languages.is_supported(d['default_language'])           # never a language we have no texts for


def test_a_country_whose_language_is_not_built_yet_starts_in_english():
    assert country_packs.defaults_for('BR')['default_language'] == 'en'    # Portuguese is planned, not supported
    assert country_packs.defaults_for('IN')['default_language'] == 'en'
    assert country_packs.defaults_for('xx')['country_code'] == 'IN'         # unknown falls back to the default country


def test_language_helpers():
    assert languages.normalize('pt-BR') == 'en' and languages.normalize('hi_IN') == 'hi'
    assert languages.direction('ar') == 'rtl' and languages.direction('hi') == 'ltr'
    assert languages.from_accept_language('fr;q=0.9,hi-IN;q=0.8,en;q=0.5') == 'hi'
    assert languages.from_accept_language('') == 'en' and languages.from_accept_language('zz') == 'en'


def test_older_free_text_country_maps_to_a_code():
    assert country_packs.country_from_name(' india ') == 'IN' and country_packs.country_from_name('Nowhere') is None


# ------------------------------------------------------------------ model and public branding


def test_a_school_starts_as_an_indian_school(org_a):
    assert locale_payload(org_a) == {'country_code': 'IN', 'timezone': 'Asia/Kolkata', 'language': 'en', 'direction': 'ltr',
                                     'currency': 'INR', 'weekend_days': [6]}


def test_branding_is_public_and_carries_the_locale(org_a, api_client):
    org_a.country_code, org_a.currency, org_a.timezone = 'AE', 'AED', 'Asia/Dubai'
    org_a.save()
    r = api_client.get('/tenants/branding/', HTTP_X_ORG_SLUG=org_a.slug)
    assert r.status_code == 200
    loc = r.json()['organization']['locale']
    assert loc['country_code'] == 'AE' and loc['currency'] == 'AED' and loc['timezone'] == 'Asia/Dubai'


def test_timetable_clock_now_follows_the_school_time_zone(org_a):
    from timetable.views_matrix import school_now
    org_a.timezone = 'Asia/Dubai'
    org_a.save()
    assert str(school_now(org_a).tzinfo) == 'Asia/Dubai'


# ------------------------------------------------------------------ admin endpoint


def test_admin_reads_and_changes_the_locale(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    got = c.get(LOCALE).json()
    assert got['currency'] == 'INR'
    opts = got['options']
    assert {c['code'] for c in opts['countries']} == set(country_packs.PACKS) and 'AED' in opts['currencies']
    assert opts['languages'] == ['en', 'hi'] and next(c for c in opts['countries'] if c['code'] == 'AE')['weekend_days'] == [5, 6]
    r = c.patch(LOCALE, {'country_code': 'ae', 'apply_country_defaults': True}, format='json')
    assert r.status_code == 200
    assert r.json() == {'country_code': 'AE', 'timezone': 'Asia/Dubai', 'language': 'en', 'direction': 'ltr',
                        'currency': 'AED', 'weekend_days': [5, 6]}
    org_a.refresh_from_db()
    assert org_a.currency == 'AED'


def test_explicit_fields_win_over_the_country_defaults(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    r = c.patch(LOCALE, {'country_code': 'AE', 'apply_country_defaults': True, 'weekend_days': [4, 5]}, format='json')
    assert r.json()['weekend_days'] == [4, 5] and r.json()['currency'] == 'AED'


def test_changing_only_the_country_keeps_the_other_settings(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    r = c.patch(LOCALE, {'country_code': 'AE'}, format='json')
    assert r.json()['country_code'] == 'AE' and r.json()['currency'] == 'INR'


@pytest.mark.parametrize('payload,field', [
    ({'country_code': 'ZZ'}, 'country_code'),
    ({'timezone': 'Mars/Olympus'}, 'timezone'),
    ({'default_language': 'xx'}, 'default_language'),
    ({'default_language': 'ar'}, 'default_language'),          # planned, not built yet
    ({'currency': 'XYZ'}, 'currency'),
    ({'weekend_days': [7]}, 'weekend_days'),
    ({'weekend_days': [5, 5]}, 'weekend_days'),
])
def test_bad_values_are_refused_and_nothing_changes(org_a, make_client, payload, field):
    c = make_client(org_a, 'school_admin')
    r = c.patch(LOCALE, payload, format='json')
    assert r.status_code == 400 and field in r.json()
    org_a.refresh_from_db()
    assert locale_payload(org_a)['currency'] == 'INR' and org_a.timezone == 'Asia/Kolkata'


def test_hindi_is_accepted_and_regional_codes_are_normalised(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    assert c.patch(LOCALE, {'default_language': 'hi-IN'}, format='json').json()['language'] == 'hi'


def test_staff_can_read_but_not_change(org_a, make_client):
    c = make_client(org_a, 'school_staff')
    assert c.get(LOCALE).status_code == 200
    assert c.patch(LOCALE, {'currency': 'AED'}, format='json').status_code == 403


def test_a_parent_cannot_change_it_and_anonymous_cannot_read_it(org_a, make_client, api_client):
    assert make_client(org_a, 'parent').patch(LOCALE, {'currency': 'AED'}, format='json').status_code == 403
    assert api_client.get(LOCALE, HTTP_X_ORG_SLUG=org_a.slug).status_code in (401, 403)


def test_one_school_cannot_change_another(org_a, org_b, make_client):
    make_client(org_a, 'school_admin').patch(LOCALE, {'currency': 'AED'}, format='json')
    org_b.refresh_from_db()
    assert org_b.currency == 'INR'


def test_the_change_is_audit_logged(org_a, make_client):
    from tenants.models import AuditLog
    make_client(org_a, 'school_admin').patch(LOCALE, {'currency': 'AED'}, format='json')
    row = AuditLog.objects.filter(action='school_locale_update').first()
    assert row is not None and 'currency' in str(row.changes if hasattr(row, 'changes') else row.__dict__)


def test_serializer_applies_defaults_helper_directly(org_a):
    apply_country_defaults(org_a, 'KE')
    assert (org_a.currency, org_a.timezone, org_a.weekend_days) == ('KES', 'Africa/Nairobi', [5, 6])
    s = LocaleSerializer(data={'currency': 'usd'}, partial=True)
    assert s.is_valid() and s.validated_data['currency'] == 'USD'


# ------------------------------------------------------------------ signup picks the country


def _signup(country=None, slug='dubai-school'):
    from rest_framework.test import APIClient
    body = {'first_name': 'Amal', 'last_name': 'Khan', 'email': f'{slug}@example.com', 'username': slug, 'password': 'SecurePass123!',
            'organization_name': 'Dubai School', 'slug': slug, 'school_name': 'Dubai School', 'address_line1': '1 Sheikh Zayed Rd',
            'city': 'Dubai', 'state': 'Dubai', 'postal_code': '00000'}
    if country is not None:
        body['country_code'] = country
    return APIClient().post('/tenants/signup/', body, format='json')


def test_signup_with_a_country_starts_with_that_countrys_settings(settings):
    settings.SIGNUP_REQUIRE_VERIFICATION = False
    assert _signup('ae').status_code == 201
    from tenants.models import Organization
    org = Organization.objects.get(slug='dubai-school')
    assert (org.country_code, org.currency, org.timezone, org.country) == ('AE', 'AED', 'Asia/Dubai', 'United Arab Emirates')


def test_signup_without_a_country_stays_indian_and_a_bad_country_is_refused(settings):
    settings.SIGNUP_REQUIRE_VERIFICATION = False
    assert _signup(None, 'plain-school').status_code == 201
    from tenants.models import Organization
    assert Organization.objects.get(slug='plain-school').currency == 'INR'
    assert _signup('ZZ', 'bad-school').status_code == 400


def test_without_a_school_the_locale_endpoint_refuses_instead_of_crashing(owner_client=None):
    from django.contrib.auth.models import User
    from rest_framework.test import APIClient
    from rest_framework_simplejwt.tokens import RefreshToken
    boss = User.objects.create_superuser('boss-loc', 'boss@loc.test', 'Boss@12345')
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(boss).access_token}')
    assert c.get(LOCALE).status_code == 400
    assert c.patch(LOCALE, {'currency': 'AED'}, format='json').status_code == 400
