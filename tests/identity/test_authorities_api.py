"""/tenants/authorities/ : CRUD, signature capture, privacy, defaults, tenancy, audit."""
import os
import re

import pytest
from PIL import Image
from rest_framework.test import APIClient

from kaksha.private_files import make_token
from tenants.models import AuditLog, SchoolAuthority

from .conftest import GIF, HTML, SVG, data_url, png, signature_png, upload

pytestmark = pytest.mark.django_db
URL = '/tenants/authorities/'


def make(client, name='Mrs Rao', designation='Principal', **kw):
    r = client.post(URL, {'name': name, 'designation': designation, 'uses': ['report_card', 'certificate'],
                          **kw}, format='json')
    assert r.status_code == 201, r.content
    return r.json()


def sign(client, aid, file=None, consent='true', **extra):
    data = {'consent': consent, **extra}
    if file is not None:
        data['file'] = file
    return client.post(f'{URL}{aid}/signature/', data, format='multipart')


def sign_json(client, aid, **body):
    return client.post(f'{URL}{aid}/signature/', body, format='json')


def test_create_list_get_update(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    a = make(admin)
    assert a['is_active'] and not a['is_default'] and not a['has_signature'] and a['signature_url'] is None
    assert a['uses'] == ['report_card', 'certificate'] and a['default_for'] == []
    assert admin.get(URL).json()[0]['id'] == a['id']
    assert admin.get(f"{URL}{a['id']}/").json()['name'] == 'Mrs Rao'
    r = admin.patch(f"{URL}{a['id']}/", {'designation': 'Head  of   School', 'uses': ['receipt', 'receipt']},
                    format='json')
    assert r.status_code == 200 and r.json()['designation'] == 'Head of School' and r.json()['uses'] == ['receipt']


@pytest.mark.parametrize('body', [{'name': ''}, {'name': '   '}, {}, {'name': 'x' * 121},
                                  {'name': 'A', 'uses': ['bogus']}, {'name': 'A', 'uses': 'report_card'}])
def test_create_validation(org_a, make_client, body):
    assert make_client(org_a, 'school_admin').post(URL, body, format='json').status_code == 400


def test_id_card_use_allowed(org_a, make_client):
    r = make_client(org_a, 'school_admin').post(URL, {'name': 'A', 'uses': ['id_card']}, format='json')
    assert r.status_code == 201


def test_delete_deactivates_keeps_signature(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    a = make(admin, is_default=True)
    sign(admin, a['id'], upload('s.png', signature_png()))
    r = admin.delete(f"{URL}{a['id']}/")
    assert r.status_code == 200 and r.json()['is_active'] is False and r.json()['is_default'] is False
    obj = SchoolAuthority.all_objects.get(pk=a['id'])
    assert obj.signature and os.path.exists(obj.signature.path)       # history kept
    assert admin.get(URL + '?is_active=true').json() == []
    assert len(admin.get(URL + '?is_active=false').json()) == 1
    assert sign(admin, a['id'], upload('s.png', signature_png())).status_code == 400
    assert admin.patch(f"{URL}{a['id']}/", {'is_active': True}, format='json').json()['is_active'] is True


# ---- signature capture -------------------------------------------------------------------
def test_signature_upload_reencoded_private(org_a, make_client, media):
    admin = make_client(org_a, 'school_admin')
    a = make(admin)
    r = sign(admin, a['id'], upload('../../s.png', signature_png((1500, 900))))
    assert r.status_code == 200, r.content
    body = r.json()
    assert body['has_signature'] and body['signed_at'] and body['consent_confirmed_at']
    assert re.match(r'^http://testserver/files/[^/]+/[0-9a-f]{32}\.png$', body['signature_url'])
    obj = SchoolAuthority.all_objects.get(pk=a['id'])
    assert obj.signature.name.startswith('signatures/') and obj.signed_by == admin.user
    assert 's.png' not in obj.signature.name
    with Image.open(obj.signature.path) as im:
        assert im.mode == 'LA' and im.size[0] <= 600 and im.size[1] <= 200
    # signed URL works (bearer capability), raw storage path is not served publicly
    assert APIClient().get(body['signature_url'].replace('http://testserver', '')).status_code == 200
    assert APIClient().get('/media/' + obj.signature.name).status_code == 404
    assert obj.signature.name not in str(body)


def test_signature_drawn_data_url(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    a = make(admin)
    r = sign_json(admin, a['id'], data_url=data_url(signature_png()), consent=True)
    assert r.status_code == 200 and r.json()['has_signature']
    assert AuditLog.objects.get(action='authority_signature_capture').changes['extra']['source'] == 'drawn'


@pytest.mark.parametrize('payload', [
    'data:image/jpeg;base64,AAAA', 'data:text/html;base64,PGh0bWw+', 'data:image/png;base64,@@@',
    'not a data url', '', 'data:image/png;base64,' + 'A' * (3 * 1024 * 1024),
    data_url(HTML), data_url(GIF), data_url(png((600, 200), (255, 255, 255))),
])
def test_signature_data_url_rejected(org_a, make_client, payload):
    admin = make_client(org_a, 'school_admin')
    a = make(admin)
    r = sign_json(admin, a['id'], data_url=payload, consent=True)
    assert r.status_code == 400 and r.json()['detail']
    assert not SchoolAuthority.all_objects.get(pk=a['id']).signature


@pytest.mark.parametrize('name,payload,ctype', [
    ('s.svg', SVG, 'image/svg+xml'), ('s.gif', GIF, 'image/gif'), ('s.png', HTML, 'image/png'),
    ('s.png', png((600, 200), (255, 255, 255)), 'image/png'),      # blank
    ('s.png', signature_png() + b'\0' * (2 * 1024 * 1024 + 1), 'image/png'),   # oversize
])
def test_signature_file_rejected(org_a, make_client, name, payload, ctype):
    admin = make_client(org_a, 'school_admin')
    a = make(admin)
    r = sign(admin, a['id'], upload(name, payload, ctype))
    assert r.status_code == 400 and r.json()['detail']
    assert not SchoolAuthority.all_objects.get(pk=a['id']).signature


@pytest.mark.parametrize('consent', [None, 'false', '', '0', 'no'])
def test_consent_required(org_a, make_client, consent):
    admin = make_client(org_a, 'school_admin')
    a = make(admin)
    data = {'file': upload('s.png', signature_png())}
    if consent is not None:
        data['consent'] = consent
    r = admin.post(f"{URL}{a['id']}/signature/", data, format='multipart')
    assert r.status_code == 400 and 'onsent' in r.json()['detail']
    assert sign_json(admin, a['id'], data_url=data_url(signature_png())).status_code == 400
    assert not SchoolAuthority.all_objects.get(pk=a['id']).signature


def test_signature_needs_exactly_one_source(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    a = make(admin)
    assert sign(admin, a['id']).status_code == 400
    r = sign(admin, a['id'], upload('s.png', signature_png()), data_url=data_url(signature_png()))
    assert r.status_code == 400


def test_replace_signature_purges_old_file_only_after_new_saved(org_a, make_client,
                                                                 django_capture_on_commit_callbacks):
    admin = make_client(org_a, 'school_admin')
    a = make(admin)
    sign(admin, a['id'], upload('s.png', signature_png()))
    old = SchoolAuthority.all_objects.get(pk=a['id']).signature.path
    # a rejected replacement keeps the old file and record
    assert sign(admin, a['id'], upload('b.png', png((600, 200), (255, 255, 255)))).status_code == 400
    assert os.path.exists(old) and SchoolAuthority.all_objects.get(pk=a['id']).signature.path == old
    with django_capture_on_commit_callbacks(execute=True):
        assert sign(admin, a['id'], upload('s2.png', signature_png((700, 250)))).status_code == 200
    new = SchoolAuthority.all_objects.get(pk=a['id']).signature.path
    assert new != old and os.path.exists(new) and not os.path.exists(old)


# ---- privacy ----------------------------------------------------------------------------
def _setup_signed(org, make_client):
    admin = make_client(org, 'school_admin')
    a = make(admin)
    sign(admin, a['id'], upload('s.png', signature_png()))
    return admin, a


def test_signature_url_for_admins_but_not_group_viewers(org_a, make_client, make_group_user_for):
    admin, a = _setup_signed(org_a, make_client)
    sup = make_client(org_a, 'super_admin', header_org=org_a)
    r = sup.get(f"{URL}{a['id']}/")
    assert r.status_code == 200 and r.json()['has_signature'] is True and r.json()['signature_url']
    owner, viewer = make_group_user_for(org_a)
    assert owner.get(f"{URL}{a['id']}/").json()['signature_url']
    vr = viewer.get(f"{URL}{a['id']}/")
    assert vr.status_code == 200 and vr.json()['signature_url'] is None and vr.json()['has_signature']
    assert admin.get(URL).json()[0]['signature_url']


@pytest.mark.parametrize('role', ['school_staff', 'parent', 'student', 'clerk', 'accountant', 'counsellor'])
def test_other_roles_forbidden(org_a, make_client, role):
    admin, a = _setup_signed(org_a, make_client)
    c = make_client(org_a, role)
    assert c.get(URL).status_code == 403
    assert c.get(f"{URL}{a['id']}/").status_code == 403
    assert c.post(URL, {'name': 'x'}, format='json').status_code == 403
    assert c.patch(f"{URL}{a['id']}/", {'name': 'x'}, format='json').status_code == 403
    assert c.delete(f"{URL}{a['id']}/").status_code == 403
    assert sign(c, a['id'], upload('s.png', signature_png())).status_code == 403


def test_super_admin_manages_signatories_in_the_selected_school(org_a, make_client):
    admin, a = _setup_signed(org_a, make_client)
    sup = make_client(org_a, 'super_admin', header_org=org_a)
    assert sup.get(URL).status_code == 200
    r = make(sup)
    assert sup.patch(f"{URL}{r['id']}/", {'name': 'Renamed'}, format='json').status_code == 200
    s = sign_json(sup, r['id'], data_url=data_url(signature_png()), consent=True)
    assert s.status_code == 200 and s.json()['has_signature']
    log = AuditLog.objects.filter(action='authority_signature_capture').latest('created_at')
    assert log.changes['extra']['consent'] is True
    assert sign_json(sup, r['id'], data_url=data_url(signature_png())).status_code == 400   # consent still required


def test_anonymous_denied(org_a, anon_client):
    assert anon_client.get(URL).status_code in (401, 403)
    assert anon_client.post(URL, {'name': 'x'}, format='json').status_code in (401, 403)


def test_signature_never_in_public_endpoints(org_a, make_client, anon_client):
    admin, a = _setup_signed(org_a, make_client)
    obj = SchoolAuthority.all_objects.get(pk=a['id'])
    for path in ('/tenants/branding/', '/tenants/identity/'):
        body = anon_client.get(path).content.decode()
        assert obj.signature.name not in body and 'signatures/' not in body
    assert anon_client.get('/media/' + obj.signature.name).status_code == 404
    assert anon_client.get('/media/signatures/').status_code == 404


def test_signed_url_expires_and_rejects_tampering(org_a, make_client, settings):
    admin, a = _setup_signed(org_a, make_client)
    url = admin.get(f"{URL}{a['id']}/").json()['signature_url'].replace('http://testserver', '')
    assert APIClient().get(url).status_code == 200
    token = url.split('/')[2]
    assert APIClient().get(f'/files/{token[:-3]}abc/s.png').status_code == 403
    settings.PRIVATE_FILE_URL_TTL_SECONDS = -1
    assert APIClient().get(url).status_code == 403


# ---- tenancy ----------------------------------------------------------------------------
def test_tenant_isolation(org_a, org_b, make_client):
    admin_a, a = _setup_signed(org_a, make_client)
    admin_b = make_client(org_b, 'school_admin')
    assert admin_b.get(URL).json() == []
    for call in (lambda: admin_b.get(f"{URL}{a['id']}/"),
                 lambda: admin_b.patch(f"{URL}{a['id']}/", {'name': 'hijack'}, format='json'),
                 lambda: admin_b.delete(f"{URL}{a['id']}/"),
                 lambda: sign(admin_b, a['id'], upload('s.png', signature_png()))):
        assert call().status_code == 404
    obj = SchoolAuthority.all_objects.get(pk=a['id'])
    assert obj.name == 'Mrs Rao' and obj.is_active
    # A's admin using B's header: refused outright
    sneaky = make_client(org_a, 'school_admin', header_org=org_b)
    assert sneaky.get(URL).status_code == 403 and sneaky.post(URL, {'name': 'x'}, format='json').status_code == 403


def test_signed_url_of_org_a_not_usable_under_org_b(org_a, org_b, make_client):
    admin_a, a = _setup_signed(org_a, make_client)
    url = admin_a.get(f"{URL}{a['id']}/").json()['signature_url'].replace('http://testserver', '')
    admin_b = make_client(org_b, 'school_admin')
    assert admin_b.get(url).status_code == 403
    assert admin_a.get(url).status_code == 200
    # a link forged for B's school pointing at A's file is only usable with a token B's API never mints
    obj = SchoolAuthority.all_objects.get(pk=a['id'])
    forged = f'/files/{make_token(obj.signature.name, org_b.id)}/s.png'
    assert admin_a.get(forged).status_code == 403


def test_signature_fk_never_crosses(org_a, org_b, make_client):
    admin_a, a = make_client(org_a, 'school_admin'), None
    r = admin_a.post(URL, {'name': 'X', 'uses': ['receipt'], 'organization': str(org_b.id)}, format='json')
    assert r.status_code == 201
    assert SchoolAuthority.all_objects.get(pk=r.json()['id']).organization_id == org_a.id


# ---- defaults per use -----------------------------------------------------------------
def test_default_per_use_demotes_others(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    a = make(admin, 'A', is_default=True)                         # default for report_card + certificate
    assert a['is_default'] and sorted(a['default_for']) == ['certificate', 'report_card']
    b = admin.post(URL, {'name': 'B', 'uses': ['certificate', 'receipt'], 'is_default': True}, format='json').json()
    a2 = admin.get(f"{URL}{a['id']}/").json()
    assert a2['default_for'] == ['report_card'] and a2['is_default'] is True      # lost only certificate
    assert sorted(b['default_for']) == ['certificate', 'receipt']
    c = admin.post(URL, {'name': 'C', 'uses': ['report_card']}, format='json').json()
    r = admin.patch(f"{URL}{c['id']}/", {'is_default': True}, format='json').json()
    assert r['default_for'] == ['report_card']
    assert admin.get(f"{URL}{a['id']}/").json()['is_default'] is False            # fully demoted
    # invariant: at most one default per (org, use)
    seen = {}
    for row in SchoolAuthority.all_objects.filter(organization=org_a):
        for u in row.default_uses:
            assert u not in seen
            seen[u] = row.pk
    # unsetting
    assert admin.patch(f"{URL}{c['id']}/", {'is_default': False}, format='json').json()['default_for'] == []


def test_default_trimmed_when_uses_change_and_cleared_on_deactivate(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    a = make(admin, is_default=True)
    r = admin.patch(f"{URL}{a['id']}/", {'uses': ['certificate']}, format='json').json()
    assert r['default_for'] == ['certificate']
    admin.patch(f"{URL}{a['id']}/", {'is_active': False}, format='json')
    assert SchoolAuthority.all_objects.get(pk=a['id']).default_uses == []


def test_default_is_per_organization(org_a, org_b, make_client):
    a = make(make_client(org_a, 'school_admin'), 'A', is_default=True)
    b = make(make_client(org_b, 'school_admin'), 'B', is_default=True)
    assert SchoolAuthority.all_objects.get(pk=a['id']).is_default
    assert SchoolAuthority.all_objects.get(pk=b['id']).is_default


# ---- group roles ------------------------------------------------------------------------
def test_group_owner_manages_viewer_cannot_write(org_a, make_client, make_group_user_for):
    owner, viewer = make_group_user_for(org_a)
    a = make(owner)
    assert sign(owner, a['id'], upload('s.png', signature_png())).status_code == 200
    assert viewer.get(URL).status_code == 200
    assert viewer.post(URL, {'name': 'x'}, format='json').status_code == 403
    assert sign(viewer, a['id'], upload('s.png', signature_png())).status_code == 403
    assert viewer.delete(f"{URL}{a['id']}/").status_code == 403


# ---- audit ------------------------------------------------------------------------------
def test_audit_rows_no_image_content(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    a = make(admin)
    sign(admin, a['id'], upload('s.png', signature_png()))
    admin.patch(f"{URL}{a['id']}/", {'designation': 'Head'}, format='json')
    admin.delete(f"{URL}{a['id']}/")
    rows = AuditLog.objects.filter(organization=org_a)
    assert {'authority_create', 'authority_signature_capture', 'authority_update',
            'authority_deactivate'} <= set(rows.values_list('action', flat=True))
    cap = rows.get(action='authority_signature_capture')
    assert cap.user == admin.profile and cap.object_id == a['id']
    assert cap.changes['extra']['authority_id'] == a['id'] and cap.changes['extra']['source'] == 'upload'
    assert 'signatures/' not in str(cap.changes) and 'base64' not in str(cap.changes)


def test_signature_endpoint_throttled(org_a, make_client, monkeypatch):
    from rest_framework.throttling import SimpleRateThrottle
    monkeypatch.setattr(SimpleRateThrottle, 'THROTTLE_RATES', {**SimpleRateThrottle.THROTTLE_RATES,
                                                               'identity_upload': '2/min'})
    admin = make_client(org_a, 'school_admin')
    a = make(admin)           # POST #1 on the list view
    codes = [sign(admin, a['id'], upload('s.png', signature_png())).status_code for _ in range(3)]
    assert codes[-1] == 429
