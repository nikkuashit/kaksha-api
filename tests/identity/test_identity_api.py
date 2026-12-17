"""GET/PUT/PATCH/DELETE /tenants/identity/, public branding, my-organization."""
import io
import os

import pytest
from PIL import Image
from rest_framework.test import APIClient

from academics.models import SchoolSettings
from tenants.models import AuditLog, OrganizationBranding

from .conftest import GIF, HTML, SVG, jpeg_with_exif, png, png_rgba, signature_png, upload

pytestmark = pytest.mark.django_db
URL = '/tenants/identity/'


def put(client, **files):
    return client.put(URL, files, format='multipart')


def test_upload_logo_and_cover_reencoded(org_a, make_client, media):
    admin = make_client(org_a, 'school_admin')
    r = put(admin, logo=upload('../../evil.php.png', png_rgba((1500, 900))),
            cover=upload('c.jpg', jpeg_with_exif((2500, 900)), 'image/jpeg'))
    assert r.status_code == 200, r.content
    body = r.json()
    assert body['logo_url'].startswith('http://testserver/media/school/logo/')
    assert body['cover_url'].startswith('http://testserver/media/branding/cover/')
    assert body['logo_updated_at'] and body['cover_updated_at']
    ss = SchoolSettings.all_objects.get(organization=org_a)
    assert 'evil' not in ss.logo.name and ss.logo.name.endswith('.png')
    with Image.open(ss.logo.path) as im:
        assert im.size == (800, 480) and im.format == 'PNG'
    cover = OrganizationBranding.objects.get(organization=org_a).cover
    with Image.open(cover.path) as im:
        assert im.format == 'JPEG' and im.size[0] <= 1920 and im.size[1] <= 600
        assert not im.getexif()
    # the public URLs actually serve without any auth
    path = body['logo_url'].replace('http://testserver', '')
    assert APIClient().get(path).status_code == 200


def test_get_identity_empty(org_a, make_client):
    r = make_client(org_a, 'school_staff').get(URL)
    assert r.status_code == 200
    assert r.json() == {'logo_url': None, 'cover_url': None, 'logo_updated_at': None, 'cover_updated_at': None,
                        'theme_color': None, 'theme_foreground': '#ffffff', 'theme_contrast': 10.36}


def test_patch_single_field_keeps_other(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    put(admin, logo=upload('l.png', png()))
    cover_before = admin.get(URL).json()['cover_url']
    r = admin.patch(URL, {'cover': upload('c.png', png((1000, 300)))}, format='multipart')
    assert r.status_code == 200 and r.json()['logo_url'] and r.json()['cover_url'] != cover_before


def test_replace_logo_removes_old_file(org_a, make_client, django_capture_on_commit_callbacks):
    admin = make_client(org_a, 'school_admin')
    put(admin, logo=upload('l.png', png()))
    old = SchoolSettings.all_objects.get(organization=org_a).logo.path
    assert os.path.exists(old)
    with django_capture_on_commit_callbacks(execute=True):
        put(admin, logo=upload('l2.png', png((50, 50))))
    new = SchoolSettings.all_objects.get(organization=org_a).logo.path
    assert new != old and os.path.exists(new) and not os.path.exists(old)


@pytest.mark.parametrize('name,payload,ctype', [
    ('x.svg', SVG, 'image/svg+xml'), ('x.png', SVG, 'image/png'), ('x.gif', GIF, 'image/gif'),
    ('x.png', GIF, 'image/png'), ('x.png', HTML, 'image/png'), ('x.png', b'', 'image/png'),
    ('x.png', b'\x89PNG\r\n\x1a\n' + HTML, 'image/png'),
])
def test_bad_files_rejected_with_message(org_a, make_client, name, payload, ctype):
    admin = make_client(org_a, 'school_admin')
    r = put(admin, logo=upload(name, payload, ctype))
    assert r.status_code == 400 and r.json()['detail']
    assert not SchoolSettings.all_objects.filter(organization=org_a, logo__gt='').exists()


def test_oversize_and_limits(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    big = png((1800, 1800), (1, 2, 3)) + b'\0' * (2 * 1024 * 1024 + 10)
    r = put(admin, logo=upload('l.png', big))
    assert r.status_code == 400 and '2 MB' in r.json()['detail']
    # cover gets 3 MB: 2.5 MB of trailing junk after a valid PNG is within limit (and stripped)
    r = put(admin, cover=upload('c.png', png((800, 300)) + b'\0' * (2 * 1024 * 1024 + 500_000)))
    assert r.status_code == 200
    r = put(admin, cover=upload('c.png', png((800, 300)) + b'\0' * (3 * 1024 * 1024 + 10)))
    assert r.status_code == 400 and '3 MB' in r.json()['detail']


def test_bomb_rejected(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    huge = io.BytesIO()
    Image.new('1', (30000, 30000), 1).save(huge, format='PNG')
    r = put(admin, logo=upload('l.png', huge.getvalue()))
    assert r.status_code == 400 and 'too large' in r.json()['detail']


def test_one_bad_file_saves_nothing(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    r = put(admin, logo=upload('l.png', png()), cover=upload('c.png', HTML))
    assert r.status_code == 400
    assert admin.get(URL).json()['logo_url'] is None


def test_no_file_is_400(org_a, make_client):
    assert put(make_client(org_a, 'school_admin')).status_code == 400


def test_delete_field(org_a, make_client, django_capture_on_commit_callbacks):
    admin = make_client(org_a, 'school_admin')
    put(admin, logo=upload('l.png', png()), cover=upload('c.png', png()))
    with django_capture_on_commit_callbacks(execute=True):
        r = admin.delete(URL + '?field=logo')
    assert r.status_code == 200 and r.json()['logo_url'] is None and r.json()['cover_url']
    assert admin.delete(URL + '?field=cover').json()['cover_url'] is None
    assert admin.delete(URL + '?field=other').status_code == 400
    assert admin.delete(URL).status_code == 400


@pytest.mark.parametrize('role', ['school_staff', 'parent', 'student', 'clerk', 'accountant'])
def test_non_admin_cannot_write_but_can_read(org_a, make_client, role):
    c = make_client(org_a, role)
    assert put(c, logo=upload('l.png', png())).status_code == 403
    assert c.delete(URL + '?field=logo').status_code == 403
    assert c.get(URL).status_code == 200


def test_anonymous_denied(org_a, anon_client):
    assert anon_client.get(URL).status_code in (401, 403)
    assert anon_client.put(URL, {}, format='multipart').status_code in (401, 403)


def test_tenant_isolation(org_a, org_b, make_client):
    a = make_client(org_a, 'school_admin')
    b = make_client(org_b, 'school_admin')
    put(a, logo=upload('l.png', png()))
    assert b.get(URL).json()['logo_url'] is None
    # admin of A pointing the header at B is refused and cannot write to B
    sneaky = make_client(org_a, 'school_admin', header_org=org_b)
    assert put(sneaky, logo=upload('l.png', png())).status_code == 403
    assert sneaky.get(URL).status_code == 403
    assert not SchoolSettings.all_objects.filter(organization=org_b, logo__gt='').exists()


def test_group_owner_can_manage_viewer_cannot(org_a, make_client, make_group_user_for):
    owner, viewer = make_group_user_for(org_a)
    assert put(owner, logo=upload('l.png', png())).status_code == 200
    assert viewer.get(URL).status_code == 200
    assert put(viewer, logo=upload('l.png', png())).status_code in (403,)


def test_audit_rows(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    put(admin, logo=upload('l.png', png()), cover=upload('c.png', png()))
    admin.delete(URL + '?field=logo')
    rows = AuditLog.objects.filter(organization=org_a)
    up = rows.get(action='identity_logo_upload')
    assert up.user == admin.profile and up.changes['extra']['field'] == 'logo'
    assert 'bytes' in up.changes['extra']
    assert rows.filter(action='identity_cover_upload').exists() and rows.filter(action='identity_logo_remove').exists()
    assert 'PNG' not in str(up.changes)


def test_throttle_scope_present(settings):
    from rest_framework.settings import api_settings
    from django.conf import settings as dj
    assert 'identity_upload' in dj.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']


def test_upload_throttled(org_a, make_client, monkeypatch):
    from rest_framework.throttling import SimpleRateThrottle
    monkeypatch.setattr(SimpleRateThrottle, 'THROTTLE_RATES', {**SimpleRateThrottle.THROTTLE_RATES,
                                                               'identity_upload': '2/min'})
    admin = make_client(org_a, 'school_admin')
    codes = [put(admin, logo=upload('l.png', png())).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert admin.get(URL).status_code == 200      # reads are not throttled by this scope


# ---- public branding + my-organization --------------------------------------------
def test_public_branding_has_logo_and_cover_not_signatures(org_a, make_client, anon_client):
    admin = make_client(org_a, 'school_admin')
    put(admin, logo=upload('l.png', png()), cover=upload('c.png', png()))
    a = admin.post('/tenants/authorities/', {'name': 'Mrs Rao', 'designation': 'Principal',
                                             'uses': ['report_card']}, format='json').json()
    admin.post(f"/tenants/authorities/{a['id']}/signature/",
               {'file': upload('s.png', signature_png()), 'consent': 'true'}, format='multipart')
    r = anon_client.get('/tenants/branding/')
    assert r.status_code == 200
    org = r.json()['organization']
    assert org['logo_url'].startswith('http://testserver/media/') and org['cover_url'].startswith('http://testserver/media/')
    assert set(org) == {'slug', 'name', 'location', 'logo_url', 'cover_url', 'theme_color', 'theme_foreground'}
    assert 'signature' not in r.content.decode().lower() and '/files/' not in r.content.decode()


def test_public_branding_backward_compatible_without_assets(org_a, anon_client):
    org = anon_client.get('/tenants/branding/').json()['organization']
    assert org['slug'] == 'school-a' and org['logo_url'] is None and org['cover_url'] is None
    assert APIClient().get('/tenants/branding/').json()['organization'] is None


def test_my_organization_includes_logo_url(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    assert admin.get('/tenants/my-organization/').json()['organization']['logo_url'] is None
    put(admin, logo=upload('l.png', png()))
    org = admin.get('/tenants/my-organization/').json()['organization']
    assert org['logo_url'].startswith('http://testserver/media/school/logo/') and 'cover_url' in org


def test_super_admin_can_set_branding_with_a_school_selected(org_a, make_client):
    sup = make_client(org_a, 'super_admin', header_org=org_a)
    assert put(sup, logo=upload('l.png', png())).status_code == 200
    assert sup.get(URL).json()['logo_url']
    assert sup.delete(URL + '?field=logo').status_code in (200, 204)


def test_super_admin_still_cannot_create_signing_authorities(org_a, make_client):
    sup = make_client(org_a, 'super_admin', header_org=org_a)
    assert sup.post('/tenants/authorities/', {'name': 'x'}, format='json').status_code == 403
