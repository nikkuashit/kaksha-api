from datetime import date
from decimal import Decimal

import pytest

from academics.models import RoomLayout
from inventory.models import Asset, AssetCategory, AssetLocation
from .ds_helpers import issues, run

KEY = 'inventory_items'


@pytest.fixture
def admin(org_a, make_client):
    return make_client(org_a, 'school_admin')


def item(code='C-1', **kw):
    base = {'asset_code': code, 'name': 'Computer', 'category': 'Computers', 'purchase_date': '2025-04-15',
            'purchase_cost': '45000'}
    base.update(kw)
    return base


def get(org, code='C-1'):
    return Asset.all_objects.get(organization=org, asset_code=code)


def test_create_and_idempotent(admin, org_a):
    data = {KEY: [item(vendor_name='ABC', serial_number='S1', condition='Good', status='in use',
                       warranty_expiry='2028-04-14', notes='n')]}
    r, done = run(admin, data)
    assert r.data['datasets'][KEY]['create'] == 1
    a = get(org_a)
    assert (a.purchase_cost, a.vendor_name, a.condition, a.status, a.warranty_expiry) == (
        Decimal('45000.00'), 'ABC', 'good', 'in_use', date(2028, 4, 14))
    assert a.category.name == 'Computers' and a.category.code == 'COMPUTER' and a.current_value > 0
    assert a.created_by is not None
    r2, _ = run(admin, data, commit=False)
    assert r2.data['datasets'][KEY]['unchanged'] == 1
    run(admin, data)
    assert Asset.all_objects.filter(organization=org_a).count() == 1
    assert AssetCategory.all_objects.filter(organization=org_a).count() == 1


def test_update_blank_keeps_and_changes(admin, org_a):
    run(admin, {KEY: [item(vendor_name='ABC', notes='keep')]})
    r, _ = run(admin, {KEY: [{'asset_code': 'c-1', 'name': 'PC', 'purchase_cost': '50000'}]})
    assert r.data['datasets'][KEY]['update'] == 1
    a = get(org_a)
    assert (a.name, a.purchase_cost, a.vendor_name, a.notes, a.purchase_date) == ('PC', Decimal('50000.00'), 'ABC', 'keep', date(2025, 4, 15))
    assert Asset.all_objects.filter(organization=org_a).count() == 1


def test_required_for_new_and_warranty_rule(admin, org_a):
    r, _ = run(admin, {KEY: [{'asset_code': 'A', 'name': 'x', 'category': 'Cat'},
                             item('B', warranty_expiry='2025-01-01'), item('OK')]}, valid_only=True)
    errs = {(i['row'], e['column']) for i in issues(r, KEY) for e in i['errors']}
    assert errs == {(2, 'purchase_date'), (2, 'purchase_cost'), (3, 'warranty_expiry')}
    assert Asset.all_objects.filter(organization=org_a).count() == 1   # bad rows do not block the good one
    # warranty vs the EXISTING purchase date on update
    r, _ = run(admin, {KEY: [{'asset_code': 'OK', 'name': 'Computer', 'category': 'Computers', 'warranty_expiry': '2024-01-01'}]},
               commit=False)
    assert r.data['datasets'][KEY]['errors'] == 1


def test_duplicate_code_and_barcode(admin, org_a):
    r, _ = run(admin, {KEY: [item('D-1', barcode='B1'), item('d-1'), item('D-2', barcode='B1')]}, valid_only=True)
    errs = {i['row'] for i in issues(r, KEY) if i['errors']}
    assert errs == {3, 4}   # later duplicate code; barcode clash with the first item's barcode only after it exists
    assert Asset.all_objects.filter(organization=org_a).count() == 1
    r, _ = run(admin, {KEY: [item('D-3', barcode='B1')]}, commit=False)
    assert r.data['datasets'][KEY]['errors'] == 1


def test_example_row_ignored(admin, org_a):
    from onboarding import registry
    ex = registry.get(KEY).example_row()
    r, _ = run(admin, {KEY: [ex, item()]})
    assert Asset.all_objects.filter(organization=org_a).count() == 1


def test_bad_values(admin):
    r, _ = run(admin, {KEY: [item('X1', purchase_cost='0'), item('X2', purchase_cost='1.234'),
                             item('X3', condition='shiny'), item('X4', purchase_date='nope')]}, commit=False)
    assert r.data['datasets'][KEY]['errors'] == 4


def test_unknown_location_is_warning(admin, org_a):
    r, _ = run(admin, {KEY: [item(location='Nowhere')]})
    assert any(w['column'] == 'location' for i in issues(r, KEY) for w in i['warnings'])
    assert get(org_a).location is None


def test_existing_location_and_category_reused(admin, org_a):
    cat = AssetCategory.all_objects.create(organization=org_a, name='Computers', code='COMP')
    loc = AssetLocation.all_objects.create(organization=org_a, name='Lab', room_number='L1')
    run(admin, {KEY: [item(category='comp', location='lab')]})
    a = get(org_a)
    assert a.category_id == cat.pk and a.location_id == loc.pk
    assert AssetCategory.all_objects.filter(organization=org_a).count() == 1


def test_rooms_sheet_resolves_location(admin, org_a):
    r, done = run(admin, {'rooms': [{'name': 'Room 101', 'rows': 2, 'columns': 2}],
                          KEY: [item(location='room 101')]})
    assert r.data['datasets'][KEY]['errors'] == 0
    a = get(org_a)
    assert a.location.name == 'Room 101' and a.location.location_type == 'classroom'
    assert RoomLayout.all_objects.filter(organization=org_a, name='Room 101').exists()
    r2, _ = run(admin, {KEY: [item(location='Room 101')]}, commit=False)
    assert r2.data['datasets'][KEY]['unchanged'] == 1
    assert AssetLocation.all_objects.filter(organization=org_a).count() == 1


def test_tenant_isolation(admin, org_a, org_b):
    other = AssetCategory.all_objects.create(organization=org_b, name='Computers', code='COMP')
    Asset.all_objects.create(organization=org_b, asset_code='C-1', name='B asset', category=other,
                             purchase_date=date(2025, 1, 1), purchase_cost=Decimal('10'), current_value=Decimal('10'))
    AssetLocation.all_objects.create(organization=org_b, name='BLab', room_number='B1')
    r, _ = run(admin, {KEY: [item(location='BLab')]})
    assert r.data['datasets'][KEY]['create'] == 1
    mine = get(org_a)
    assert mine.category.organization_id == org_a.pk and mine.location is None
    assert Asset.all_objects.get(organization=org_b, asset_code='C-1').name == 'B asset'
    assert AssetCategory.all_objects.filter(organization=org_a).count() == 1
