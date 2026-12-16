"""Theme colour: pure helpers (WCAG maths + validation) and the /tenants/identity/ contract."""
import pytest

from kaksha import theme_color as tc

from .conftest import upload

pytestmark = pytest.mark.django_db
URL = '/tenants/identity/'


# ---- pure helpers (known WCAG values) --------------------------------------------------------
def test_hex_to_rgb():
    assert tc.hex_to_rgb('#1e3a8a') == (30, 58, 138)
    assert tc.hex_to_rgb('#FFFFFF') == (255, 255, 255)
    for bad in ('1e3a8a', '#abc', '#1e3a8', '#1e3a8a0', '#gggggg', '', None, 12, '#1e3a8a\n'):
        with pytest.raises(tc.ThemeColorError):
            tc.hex_to_rgb(bad)


def test_relative_luminance_known_values():
    assert tc.relative_luminance('#000000') == 0
    assert tc.relative_luminance('#ffffff') == pytest.approx(1.0)
    assert tc.relative_luminance('#ff0000') == pytest.approx(0.2126, abs=1e-4)
    assert tc.relative_luminance('#00ff00') == pytest.approx(0.7152, abs=1e-4)
    assert tc.relative_luminance('#0000ff') == pytest.approx(0.0722, abs=1e-4)
    assert tc.relative_luminance('#767676') == pytest.approx(0.1812, abs=1e-3)   # WCAG's classic 4.54:1 grey


def test_contrast_ratio_known_values():
    assert tc.contrast_ratio('#000000', '#ffffff') == pytest.approx(21.0)
    assert tc.contrast_ratio('#ffffff', '#000000') == pytest.approx(21.0)       # symmetric
    assert tc.contrast_ratio('#ffffff', '#ffffff') == pytest.approx(1.0)
    assert tc.contrast_ratio('#767676', '#ffffff') == pytest.approx(4.54, abs=0.01)
    assert tc.contrast_ratio('#777777', '#ffffff') == pytest.approx(4.48, abs=0.01)
    assert tc.contrast_ratio('#0000ff', '#ffffff') == pytest.approx(8.59, abs=0.01)
    assert tc.contrast_ratio('#ff0000', '#ffffff') == pytest.approx(4.0, abs=0.01)


def test_best_foreground():
    assert tc.best_foreground('#1e3a8a') == '#ffffff'      # navy
    assert tc.best_foreground('#000000') == '#ffffff'
    assert tc.best_foreground('#fde047') == '#0f172a'      # yellow
    assert tc.best_foreground('#ffffff') == '#0f172a'
    assert tc.best_foreground('#22c55e') == '#0f172a'      # mid green reads better with dark text
    assert tc.theme_contrast('#1e3a8a') == pytest.approx(10.36, abs=0.01)


def test_tint_and_shade():
    assert tc.tint('#000000', 0) == '#000000' and tc.tint('#123456', 1) == '#ffffff'
    assert tc.tint('#000000', 0.5) == '#808080'
    assert tc.shade('#ffffff', 0.5) == '#808080' and tc.shade('#123456', 0) == '#123456'
    assert tc.shade('#ffffff', 1) == '#000000'
    assert tc.tint('#1e3a8a', 5) == '#ffffff' and tc.shade('#1e3a8a', -1) == '#1e3a8a'   # clamped
    assert tc.relative_luminance(tc.tint('#1e3a8a', 0.92)) > 0.85
    assert tc.ink_on_white('#1e3a8a') == '#1e3a8a'
    assert tc.contrast_ratio(tc.ink_on_white('#fde047'), '#ffffff') >= 4.5


VALID = [
    ('#1e3a8a', '#1e3a8a'), ('#1E3A8A', '#1e3a8a'), ('#B91C1C', '#b91c1c'), ('#0f766e', '#0f766e'),
    ('#fde047', '#fde047'), ('#e5e5e5', '#e5e5e5'),
]
RESETS = ['', None, '   ']
REJECTED = [
    ('1e3a8a', 'hex colour'), ('#abc', 'hex colour'), ('#1e3a8', 'hex colour'), ('#1e3a8aa', 'hex colour'),
    ('#gggggg', 'hex colour'), ('red', 'hex colour'), (' #1e3a8a', 'hex colour'), ('#1e3a8a\n', 'hex colour'),
    ('#1e3a8a;', 'hex colour'), ('rgb(1,2,3)', 'hex colour'), (123456, 'hex colour'), ([], 'hex colour'),
    ("#1e3a8a'; DROP TABLE tenants_organizationbranding;--", 'hex colour'),
    ('<script>alert(1)</script>', 'hex colour'), ('"><img src=x onerror=alert(1)>', 'hex colour'),
    ('#ffffff', 'too light'), ('#fafafa', 'too light'), ('#ffff00', 'too light'), ('#f0f0f0', 'too light'),
    ('#000000', 'too dark'), ('#050505', 'too dark'), ('#0a0a0a', 'too dark'),
]


@pytest.mark.parametrize('raw,expected', VALID)
def test_validate_valid(raw, expected):
    assert tc.validate_theme_color(raw) == expected


@pytest.mark.parametrize('raw', RESETS)
def test_validate_reset(raw):
    assert tc.validate_theme_color(raw) is None


@pytest.mark.parametrize('raw,word', REJECTED)
def test_validate_rejected(raw, word):
    with pytest.raises(tc.ThemeColorError) as exc:
        tc.validate_theme_color(raw)
    assert word in str(exc.value)


def test_light_message_is_clear():
    with pytest.raises(tc.ThemeColorError) as exc:
        tc.validate_theme_color('#ffffff')
    assert str(exc.value) == 'This colour is too light for text on it. Pick a darker colour.'


def test_every_accepted_colour_has_enough_contrast():
    import itertools
    for r, g, b in itertools.product(range(0, 256, 51), repeat=3):
        c = '#%02x%02x%02x' % (r, g, b)
        try:
            ok = tc.validate_theme_color(c)
        except tc.ThemeColorError:
            continue
        assert tc.theme_contrast(ok) >= 3.0 and 0.01 <= tc.relative_luminance(ok) <= 0.85


# ---- API ----------------------------------------------------------------------------------------
def patch(client, body, fmt='json'):
    return client.patch(URL, body, format=fmt)


@pytest.mark.parametrize('raw,expected', VALID)
def test_api_sets_and_normalises_json(org_a, make_client, raw, expected):
    admin = make_client(org_a, 'school_admin')
    r = patch(admin, {'theme_color': raw})
    assert r.status_code == 200, r.content
    body = r.json()
    assert body['theme_color'] == expected
    assert body['theme_foreground'] == tc.best_foreground(expected)
    assert body['theme_contrast'] == tc.theme_contrast(expected)
    assert admin.get(URL).json()['theme_color'] == expected


def test_api_multipart_and_put(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    r = admin.patch(URL, {'theme_color': '#0F766E'}, format='multipart')
    assert r.status_code == 200 and r.json()['theme_color'] == '#0f766e'
    r = admin.put(URL, {'theme_color': '#B91C1C'}, format='json')
    assert r.status_code == 200 and r.json()['theme_color'] == '#b91c1c'


def test_api_theme_with_logo_in_one_multipart_call(org_a, make_client):
    from .conftest import png
    admin = make_client(org_a, 'school_admin')
    r = admin.patch(URL, {'theme_color': '#0f766e', 'logo': upload('l.png', png())}, format='multipart')
    assert r.status_code == 200 and r.json()['theme_color'] == '#0f766e' and r.json()['logo_url']


@pytest.mark.parametrize('reset', ['', None])
def test_api_reset_json(org_a, make_client, reset):
    admin = make_client(org_a, 'school_admin')
    patch(admin, {'theme_color': '#0f766e'})
    r = patch(admin, {'theme_color': reset})
    assert r.status_code == 200 and r.json()['theme_color'] is None
    assert r.json()['theme_foreground'] == '#ffffff'         # describes the default navy


def test_api_reset_multipart_empty_string(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    patch(admin, {'theme_color': '#0f766e'})
    r = admin.patch(URL, {'theme_color': ''}, format='multipart')
    assert r.status_code == 200 and r.json()['theme_color'] is None


@pytest.mark.parametrize('raw,word', REJECTED)
def test_api_rejects(org_a, make_client, raw, word):
    admin = make_client(org_a, 'school_admin')
    patch(admin, {'theme_color': '#0f766e'})
    r = patch(admin, {'theme_color': raw})
    assert r.status_code == 400 and word in r.json()['detail']
    assert admin.get(URL).json()['theme_color'] == '#0f766e'     # unchanged


def test_api_light_colour_message(org_a, make_client):
    r = patch(make_client(org_a, 'school_admin'), {'theme_color': '#ffffff'})
    assert r.status_code == 400
    assert r.json()['detail'] == 'This colour is too light for text on it. Pick a darker colour.'


def test_api_empty_patch_still_400(org_a, make_client):
    assert patch(make_client(org_a, 'school_admin'), {}).status_code == 400


def test_api_bad_theme_does_not_save_other_files(org_a, make_client):
    from .conftest import png
    admin = make_client(org_a, 'school_admin')
    r = admin.patch(URL, {'theme_color': 'nope', 'logo': upload('l.png', png())}, format='multipart')
    assert r.status_code == 400
    assert admin.get(URL).json()['logo_url'] is None


@pytest.mark.parametrize('role', ['school_staff', 'parent', 'student'])
def test_non_admin_cannot_write_theme(org_a, make_client, role):
    r = patch(make_client(org_a, role), {'theme_color': '#0f766e'})
    assert r.status_code == 403
    assert make_client(org_a, 'school_admin').get(URL).json()['theme_color'] is None


def test_anonymous_cannot_write_theme(org_a, anon_client):
    assert anon_client.patch(URL, {'theme_color': '#0f766e'}, format='json').status_code in (401, 403)


def test_any_role_can_read_theme(org_a, make_client):
    patch(make_client(org_a, 'school_admin'), {'theme_color': '#0f766e'})
    assert make_client(org_a, 'parent').get(URL).json()['theme_color'] == '#0f766e'


def test_tenant_isolation(org_a, org_b, make_client):
    patch(make_client(org_a, 'school_admin'), {'theme_color': '#b91c1c'})
    b = make_client(org_b, 'school_admin')
    assert b.get(URL).json()['theme_color'] is None
    patch(b, {'theme_color': '#0f766e'})
    assert make_client(org_a, 'school_admin').get(URL).json()['theme_color'] == '#b91c1c'
    # org B's admin pointing the header at org A is refused or sees only its own school's data
    cross = make_client(org_b, 'school_admin', header_org=org_a)
    r = cross.get(URL)
    assert r.status_code == 403
    assert cross.patch(URL, {'theme_color': '#111111'}, format='json').status_code == 403
    assert make_client(org_a, 'school_admin').get(URL).json()['theme_color'] == '#b91c1c'


def test_public_branding_exposes_theme(org_a, org_b, make_client, anon_client):
    patch(make_client(org_a, 'school_admin'), {'theme_color': '#fde047'})
    r = anon_client.get('/tenants/branding/')
    org = r.json()['organization']
    assert org['theme_color'] == '#fde047' and org['theme_foreground'] == '#0f172a'
    from rest_framework.test import APIClient
    client_b = APIClient()
    client_b.credentials(HTTP_X_ORG_SLUG=org_b.slug)
    other = client_b.get('/tenants/branding/').json()['organization']
    assert other['theme_color'] is None and other['theme_foreground'] == '#ffffff'


def test_my_organization_exposes_theme(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    patch(admin, {'theme_color': '#0f766e'})
    for role in ('school_admin', 'parent'):
        org = make_client(org_a, role).get('/tenants/my-organization/').json()['organization']
        assert org['theme_color'] == '#0f766e' and org['theme_foreground'] == '#ffffff'


def test_theme_change_audited_with_field_name_only(org_a, make_client):
    from tenants.models import AuditLog
    admin = make_client(org_a, 'school_admin')
    patch(admin, {'theme_color': '#0f766e'})
    patch(admin, {'theme_color': '#0f766e'})            # unchanged: no second row
    rows = list(AuditLog.objects.filter(organization=org_a, action='identity_theme_color_update'))
    assert len(rows) == 1
    assert rows[0].changes['extra'] == {'field': 'theme_color'}
    assert '0f766e' not in str(rows[0].changes)
    patch(admin, {'theme_color': None})
    assert AuditLog.objects.filter(organization=org_a, action='identity_theme_color_update').count() == 2


def test_failed_theme_not_audited(org_a, make_client):
    from tenants.models import AuditLog
    patch(make_client(org_a, 'school_admin'), {'theme_color': 'bad'})
    assert not AuditLog.objects.filter(action='identity_theme_color_update').exists()
