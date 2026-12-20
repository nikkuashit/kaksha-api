"""Saved list views and pinned menu items: private to the person and to one school, checked against a whitelist."""
import uuid

import pytest

from accounts.models import SavedView, UserFavorite

pytestmark = pytest.mark.django_db
SV, FAV = '/accounts/saved-views/', '/accounts/favorites/'
SECTION = str(uuid.uuid4())


def save(client, name='Class 5 active', screen='students', **params):
    return client.post(SV, {'screen': screen, 'name': name, 'params': params or {'status': 'active', 'section': SECTION}}, format='json')


# ------------------------------------------------------------------ saved views


def test_save_list_rename_and_delete(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    r = save(c)
    assert r.status_code == 201 and r.json()['params'] == {'status': 'active', 'section': SECTION}
    vid = r.json()['id']
    assert [v['name'] for v in c.get(SV, {'screen': 'students'}).json()['results']] == ['Class 5 active']
    assert c.get(SV, {'screen': 'employees'}).json()['results'] == []
    assert c.patch(f'{SV}{vid}/', {'name': 'Renamed'}, format='json').json()['name'] == 'Renamed'
    assert c.delete(f'{SV}{vid}/').status_code == 204 and not SavedView.objects.exists()


def test_empty_and_unknown_filters_are_cleaned_or_refused(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    r = save(c, name='x', status='active', search='  ', rte='')
    assert r.status_code == 201 and r.json()['params'] == {'status': 'active'}             # blanks are dropped
    assert 'cannot be saved' in str(save(c, name='y', screen='students', password='x').json())
    assert 'cannot be saved' in str(save(c, name='z', screen='employees', section=SECTION).json())     # a students-only filter
    assert 'valid id' in str(save(c, name='a', section='not-a-uuid').json())
    assert 'must be one of' in str(save(c, name='b', status='deleted').json())
    assert 'too long' in str(save(c, name='c', search='x' * 101).json())
    assert 'no filters' in str(save(c, name='d', search='').json())
    assert SavedView.objects.count() == 1


def test_rte_flag_is_only_ever_true(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    assert save(c, name='rte', rte='true').json()['params'] == {'rte': 'true'}
    assert save(c, name='not rte', rte='false', status='active').json()['params'] == {'status': 'active'}


def test_names_are_unique_per_person_and_screen_and_the_total_is_capped(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    assert save(c, name='Mine').status_code == 201
    assert save(c, name='mine').status_code == 400                                       # same name, any case
    assert save(c, name='Mine', screen='employees', status='active').status_code == 201  # another screen: fine
    for i in range(SavedView.MAX_PER_SCREEN - 1):
        assert save(c, name=f'v{i}').status_code == 201
    over = save(c, name='one too many')
    assert over.status_code == 400 and 'Remove one first' in over.json()['detail']
    assert save(c, name='   ').status_code == 400 and save(c, name='n' * 61).status_code == 400


def test_a_view_is_private_to_its_owner_and_its_school(org_a, org_b, make_client):
    mine = make_client(org_a, 'school_admin')
    vid = save(mine).json()['id']
    other_admin = make_client(org_a, 'school_admin')
    assert other_admin.get(SV).json()['results'] == []
    assert other_admin.patch(f'{SV}{vid}/', {'name': 'x'}, format='json').status_code == 404
    assert other_admin.delete(f'{SV}{vid}/').status_code == 404
    elsewhere = make_client(org_b, 'school_admin')
    assert elsewhere.get(SV).json()['results'] == [] and elsewhere.delete(f'{SV}{vid}/').status_code == 404
    assert SavedView.objects.count() == 1


def test_only_office_and_teaching_staff_have_lists_to_save(org_a, make_client):
    for role in ('school_admin', 'school_staff', 'clerk', 'counsellor', 'accountant', 'nurse'):
        assert make_client(org_a, role).get(SV).status_code == 200, role
    for role in ('parent', 'student', 'driver'):
        assert make_client(org_a, role).get(SV).status_code == 403, role
        assert make_client(org_a, role).get(FAV).status_code == 403, role


# ------------------------------------------------------------------ favorites


def test_favorites_are_an_ordered_list_that_a_put_replaces(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    assert c.get(FAV).json() == {'items': []}
    assert c.put(FAV, {'items': ['fees', 'students', 'timetable-locate']}, format='json').json()['items'] == ['fees', 'students', 'timetable-locate']
    assert c.get(FAV).json()['items'] == ['fees', 'students', 'timetable-locate']
    assert c.put(FAV, {'items': ['students', 'fees']}, format='json').status_code == 200
    assert c.get(FAV).json()['items'] == ['students', 'fees'] and UserFavorite.objects.count() == 2
    assert c.put(FAV, {'items': []}, format='json').status_code == 200 and not UserFavorite.objects.exists()


def test_favorites_drop_duplicates_and_refuse_bad_ids_and_too_many(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    assert c.put(FAV, {'items': ['Fees', 'fees', ' fees ']}, format='json').json()['items'] == ['fees']
    for bad in ('has space', '../etc', '<script>', '', 'x' * 81, 'UPPER CASE'):
        assert c.put(FAV, {'items': [bad]}, format='json').status_code == 400, bad
    assert c.put(FAV, {'items': 'fees'}, format='json').status_code == 400
    too_many = [f'item-{i}' for i in range(UserFavorite.MAX_PER_USER + 1)]
    assert c.put(FAV, {'items': too_many}, format='json').status_code == 400
    assert c.get(FAV).json()['items'] == ['fees']                                          # a refused PUT changes nothing


def test_favorites_are_per_person_and_per_school(org_a, org_b, make_client):
    a = make_client(org_a, 'school_admin')
    a.put(FAV, {'items': ['fees']}, format='json')
    assert make_client(org_a, 'school_admin').get(FAV).json()['items'] == []
    assert make_client(org_b, 'school_admin').get(FAV).json()['items'] == []
    assert a.get(FAV).json()['items'] == ['fees']
