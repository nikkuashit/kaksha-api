from datetime import date

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from inventory.models import Asset, AssetCategory, AssetLocation, AssetTransfer

URL = '/inventory/'


def _cat(org, code='C1'):
    return AssetCategory.all_objects.create(organization=org, name=f'Cat {code}', code=code, category_type='other')


def _loc(org, name='Room'):
    return AssetLocation.all_objects.create(organization=org, name=name, building='B', room_number=name)


def _asset(org, code='A1', **kw):
    cat = kw.pop('category', None) or _cat(org, code)
    loc = kw.pop('location', None) or _loc(org, code)
    return Asset.all_objects.create(
        organization=org, name='Laptop', category=cat, asset_code=code, purchase_date=date(2024, 1, 1),
        purchase_cost=1000, current_value=1000, location=loc, **kw)


@pytest.mark.django_db
@pytest.mark.parametrize('role', ['student', 'parent', 'driver'])
def test_role_matrix_denied(org_a, make_client, role):
    a = _asset(org_a)
    c = make_client(org_a, role)
    assert c.get(URL + 'assets/').status_code == 403
    assert c.post(URL + 'categories/', {'name': 'x', 'code': 'x'}, format='json').status_code == 403
    assert c.post(f'{URL}assets/{a.id}/dispose_asset/').status_code == 403
    assert c.post(URL + 'assets/bulk_update_depreciation/').status_code == 403


@pytest.mark.django_db
def test_staff_vs_admin(org_a, make_client):
    a = _asset(org_a)
    staff = make_client(org_a, 'school_staff')
    admin = make_client(org_a, 'school_admin')
    assert staff.get(URL + 'assets/').status_code == 200
    assert staff.post(URL + 'categories/', {'name': 'x', 'code': 'x'}, format='json').status_code == 403
    assert staff.post(f'{URL}assets/{a.id}/dispose_asset/').status_code == 403
    assert admin.post(f'{URL}assets/{a.id}/dispose_asset/').status_code == 200
    assert admin.post(f'{URL}assets/{a.id}/dispose_asset/').status_code == 400


@pytest.mark.django_db
def test_cross_tenant_and_bulk_depreciation(org_a, org_b, make_client):
    ab = _asset(org_b, 'B1', status='active')
    aa = _asset(org_a, 'A1', status='active')
    admin = make_client(org_a, 'school_admin')
    body = admin.get(URL + 'assets/').json()
    rows = body['results'] if isinstance(body, dict) else body
    assert [r['asset_code'] for r in rows] == ['A1']
    assert admin.get(f'{URL}assets/{ab.id}/').status_code == 404
    assert admin.post(f'{URL}assets/{ab.id}/dispose_asset/').status_code == 404
    r = admin.post(URL + 'assets/bulk_update_depreciation/')
    assert r.status_code == 200
    assert r.json()['count'] == 1
    # the same code may exist in another school; duplicate within a school is a 400
    cat = _cat(org_a, 'C9')
    payload = {'name': 'N', 'category': str(cat.id), 'asset_code': 'B1', 'purchase_date': '2024-01-01',
               'purchase_cost': '10.00', 'current_value': '10.00'}
    assert admin.post(URL + 'assets/', payload, format='json').status_code == 201
    assert admin.post(URL + 'assets/', payload, format='json').status_code == 400
    # foreign category rejected
    foreign = _cat(org_b, 'F1')
    payload.update(asset_code='Z9', category=str(foreign.id))
    assert admin.post(URL + 'assets/', payload, format='json').status_code == 400


@pytest.mark.django_db
def test_complete_transfer_requires_approval(org_a, make_client):
    from hr.models import EmployeeProfile
    admin = make_client(org_a, 'school_admin')
    # school_admin profiles get an EmployeeProfile automatically (approvals need one)
    assert EmployeeProfile.all_objects.filter(user=admin.user, organization=org_a).exists()
    a = _asset(org_a)
    dest = _loc(org_a, 'Dest')
    r = admin.post(f'{URL}assets/{a.id}/transfer_asset/', {'to_location': str(dest.id), 'reason': 'x'}, format='json')
    assert r.status_code == 201, r.content
    tid = r.json()['transfer']['id']
    assert admin.post(f'{URL}transfers/{tid}/complete/').status_code == 400  # never approved
    assert admin.post(f'{URL}transfers/{tid}/approve/').status_code == 200
    assert admin.post(f'{URL}transfers/{tid}/complete/').status_code == 200
    # cancelled one cannot be completed
    r = admin.post(f'{URL}assets/{a.id}/transfer_asset/', {'to_location': str(_loc(org_a, 'D2').id), 'reason': 'x'}, format='json')
    t2 = r.json()['transfer']['id']
    assert admin.post(f'{URL}transfers/{t2}/cancel/').status_code == 200
    assert admin.post(f'{URL}transfers/{t2}/complete/').status_code == 400
    assert AssetTransfer.objects.get(pk=t2).status == 'cancelled'


@pytest.mark.django_db
def test_maintenance_document_validation(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    a = _asset(org_a)
    base = {'maintenance_type': 'routine', 'maintenance_date': '2025-01-01', 'description': 'd', 'cost': '1.00'}
    exe = SimpleUploadedFile('x.exe', b'MZ')
    r = admin.post(f'{URL}assets/{a.id}/record_maintenance/', {**base, 'document': exe}, format='multipart')
    assert r.status_code == 400
