"""Regression tests: houses (3.4 a-e)."""
from datetime import date

import pytest
from django.db import IntegrityError, transaction

from houses import services
from houses.models import EventEntry, House, HouseEvent, HousePointEntry, StudentHouse
from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db


def mk_house(org, name, **kw):
    return House.all_objects.create(organization=org, name=name, **kw)


@pytest.fixture
def kids(org_a):
    section = make_section(make_grade(make_year(org_a), 5))
    return [make_student(org_a, section) for _ in range(4)]


# ---- 3.4a soft-deleted students
def test_3_4a_soft_deleted_students_hidden_everywhere(org_a, make_client, kids):
    admin = make_client(org_a)
    red = mk_house(org_a, 'Red')
    for s in kids[:2]:
        StudentHouse.all_objects.create(organization=org_a, student=s, house=red)
    kids[0].soft_delete()
    board = admin.get('/houses/houses/leaderboard/').json()['results']
    assert board[0]['members'] == 1
    assert [m['student'] for m in admin.get(f'/houses/houses/{red.id}/members/').json()] == [str(kids[1].id)]
    rows = admin.get('/houses/memberships/').json()['results']
    assert [r['student'] for r in rows] == [str(kids[1].id)]
    assert admin.get(f'/houses/houses/{red.id}/').json()['member_count'] == 1
    # auto-assign balances on live members only
    blue = mk_house(org_a, 'Blue')
    StudentHouse.all_objects.create(organization=org_a, student=kids[2], house=blue)
    # live counts are 1 and 1, so the last student can land in either (counting the deleted one,
    # red would have 2 and blue would always win)
    chosen = {services.auto_assign(org_a, kids[3:], [red, blue], seed=n, by_gender=False)[0][1].id
              for n in range(20)}
    assert chosen == {red.id, blue.id}


def test_3_4a_deactivation_not_blocked_by_deleted_members_only(org_a, make_client, kids):
    admin = make_client(org_a)
    red = mk_house(org_a, 'Red')
    StudentHouse.all_objects.create(organization=org_a, student=kids[0], house=red)
    kids[0].soft_delete()
    assert admin.patch(f'/houses/houses/{red.id}/', {'is_active': False}, format='json').status_code == 200


def test_3_4a_event_publish_skips_deleted_student(org_a, make_client, kids):
    admin = make_client(org_a)
    red = mk_house(org_a, 'Red')
    ev = HouseEvent.objects.create(organization=org_a, name='E', date=date(2026, 12, 5), points_scheme={'1': 10})
    for s in kids[:2]:
        StudentHouse.all_objects.create(organization=org_a, student=s, house=red)
        EventEntry.objects.create(event=ev, student=s, position=1)
    kids[0].soft_delete()
    out = admin.post(f'/houses/events/{ev.id}/publish_results/', {}, format='json').json()
    assert out['total_points'] == 10


# ---- 3.4b strict booleans
@pytest.mark.parametrize('value', ['f', 'off', 'false', '0', 'no', 'n', 'False', 'FALSE', 0, False])
def test_3_4b_false_spellings_do_not_bypass_members_block(org_a, make_client, kids, value):
    admin = make_client(org_a)
    red = mk_house(org_a, 'Red')
    StudentHouse.all_objects.create(organization=org_a, student=kids[0], house=red)
    r = admin.patch(f'/houses/houses/{red.id}/', {'is_active': value}, format='json')
    assert r.status_code == 409, (value, r.content)
    red.refresh_from_db()
    assert red.is_active is True and StudentHouse.all_objects.filter(house=red).count() == 1


@pytest.mark.parametrize('value', ['maybe', 'banana', [1], {'a': 1}, '2'])
def test_3_4b_garbage_boolean_is_400(org_a, make_client, kids, value):
    admin = make_client(org_a)
    red = mk_house(org_a, 'Red')
    StudentHouse.all_objects.create(organization=org_a, student=kids[0], house=red)
    assert admin.patch(f'/houses/houses/{red.id}/', {'is_active': value}, format='json').status_code == 400
    assert admin.get('/houses/houses/?is_active=banana').status_code == 400
    red.refresh_from_db()
    assert red.is_active is True


def test_3_4b_list_filter_and_true_values(org_a, make_client):
    admin = make_client(org_a)
    mk_house(org_a, 'Red')
    mk_house(org_a, 'Old', is_active=False)
    names = lambda q: sorted(h['name'] for h in admin.get(f'/houses/houses/?is_active={q}').json()['results'])
    assert names('1') == ['Red'] and names('on') == ['Red'] and names('true') == ['Red']
    assert names('0') == ['Old'] and names('off') == ['Old'] and names('f') == ['Old']


def test_3_4b_explicit_unassign_flag_parsed_strictly(org_a, make_client, kids):
    admin = make_client(org_a)
    red = mk_house(org_a, 'Red')
    StudentHouse.all_objects.create(organization=org_a, student=kids[0], house=red)
    assert admin.patch(f'/houses/houses/{red.id}/?unassign=off', {'is_active': 'off'}, format='json').status_code == 409
    assert admin.patch(f'/houses/houses/{red.id}/', {'is_active': 'off', 'unassign': 'x'},
                       format='json').status_code == 400
    assert admin.patch(f'/houses/houses/{red.id}/', {'is_active': 'off', 'unassign': 'on'},
                       format='json').status_code == 200
    assert not StudentHouse.all_objects.filter(house=red).exists()


# ---- 3.4c bad input
@pytest.mark.parametrize('path,body', [
    ('assign', {'students': 5}), ('assign', {'students': {'a': 1}}), ('assign', {'students': [[1]]}),
    ('unassign', {'students': 5}), ('unassign', {'students': 'abc'}),
    ('auto_assign', {'houses': 5}), ('auto_assign', {'seed': [1]}), ('auto_assign', {'seed': {'a': 1}}),
    ('auto_assign', {'houses': [[1]]}), ('auto_assign', {'grade': [1]}),
])
def test_3_4c_non_iterable_or_unhashable_inputs_are_400(org_a, make_client, kids, path, body):
    admin = make_client(org_a)
    red = mk_house(org_a, 'Red')
    if path == 'assign':
        body = {'house': str(red.id), **body}
    r = admin.post(f'/houses/memberships/{path}/', body, format='json')
    assert r.status_code == 400, (path, body, r.status_code)
    assert StudentHouse.all_objects.count() == 0


def test_3_4c_list_bodies_and_event_participants_are_400(org_a, make_client, kids):
    admin = make_client(org_a)
    mk_house(org_a, 'Red')
    assert admin.post('/houses/memberships/auto_assign/', [1, 2], format='json').status_code == 400
    assert admin.post('/houses/memberships/assign/', [1], format='json').status_code == 400
    ev = admin.post('/houses/events/', {'name': 'E', 'date': '2026-12-05'}, format='json').json()
    assert admin.post(f"/houses/events/{ev['id']}/add_participants/", {'students': 5}, format='json').status_code == 400
    assert admin.post(f"/houses/events/{ev['id']}/remove_participants/", {'students': 5},
                      format='json').status_code == 400
    assert admin.post(f"/houses/events/{ev['id']}/publish_results/", [1], format='json').status_code == 400


def test_3_4c_valid_seed_forms_still_work(org_a, make_client, kids):
    admin = make_client(org_a)
    mk_house(org_a, 'Red')
    assert admin.post('/houses/memberships/auto_assign/', {'seed': 'abc', 'preview': True},
                      format='json').status_code == 200
    assert admin.post('/houses/memberships/auto_assign/', {'seed': 7, 'preview': True}, format='json').status_code == 200


# ---- 3.4d inactive houses / events
def test_3_4d_inactive_house_rejects_points(org_a, make_client):
    admin = make_client(org_a)
    old = mk_house(org_a, 'Old', is_active=False)
    r = admin.post('/houses/points/', {'house': str(old.id), 'points': 5, 'reason': 'x', 'date': '2026-12-01'},
                   format='json')
    assert r.status_code == 400
    assert not HousePointEntry.all_objects.exists()
    live = mk_house(org_a, 'Live')
    assert admin.post('/houses/points/', {'house': str(live.id), 'points': 5, 'reason': 'x', 'date': '2026-12-01'},
                      format='json').status_code == 201


def test_3_4d_inactive_event_rejects_participants_and_results(org_a, make_client, kids):
    admin = make_client(org_a)
    ev = admin.post('/houses/events/', {'name': 'E', 'date': '2026-12-05'}, format='json').json()
    assert admin.delete(f"/houses/events/{ev['id']}/").status_code == 204
    assert admin.post(f"/houses/events/{ev['id']}/add_participants/", {'students': [str(kids[0].id)]},
                      format='json').status_code == 400
    assert admin.post(f"/houses/events/{ev['id']}/publish_results/", {}, format='json').status_code == 400
    assert not HouseEvent.objects.get(pk=ev['id']).results_published


def test_3_4d_publish_skips_members_of_inactive_house(org_a, make_client, kids):
    admin = make_client(org_a)
    old = mk_house(org_a, 'Old')
    ev = HouseEvent.objects.create(organization=org_a, name='E', date=date(2026, 12, 5), points_scheme={'1': 10})
    StudentHouse.all_objects.create(organization=org_a, student=kids[0], house=old)
    EventEntry.objects.create(event=ev, student=kids[0], position=1)
    old.is_active = False
    old.save()
    out = admin.post(f'/houses/events/{ev.id}/publish_results/', {}, format='json').json()
    assert out['total_points'] == 0 and out['students_in_inactive_house'] == [str(kids[0].id)]
    assert not HousePointEntry.all_objects.exists()


# ---- 3.4e name reuse
def test_3_4e_deactivated_name_can_be_reused(org_a, make_client):
    admin = make_client(org_a)
    r = admin.post('/houses/houses/', {'name': 'Red', 'colour': '#ff0000'}, format='json')
    assert r.status_code == 201
    assert admin.post('/houses/houses/', {'name': 'RED'}, format='json').status_code == 400
    assert admin.delete(f"/houses/houses/{r.json()['id']}/").status_code == 204
    again = admin.post('/houses/houses/', {'name': 'Red', 'colour': '#ff0000'}, format='json')
    assert again.status_code == 201, again.content
    # reactivating the old one would clash with the live 'Red'
    assert admin.patch(f"/houses/houses/{r.json()['id']}/", {'is_active': True}, format='json').status_code == 400
    # and the DB constraint backs it up
    with pytest.raises(IntegrityError), transaction.atomic():
        House.all_objects.create(organization=org_a, name='Red')
    # other schools are independent
    assert House.all_objects.filter(name='Red').count() == 2


def test_3_4e_constraint_is_conditional_on_active_rows():
    constraint = next(c for c in House._meta.constraints if c.name == 'uniq_active_house_name_per_org')
    assert constraint.condition is not None
    assert not any(c.name == 'uniq_house_name_per_org' for c in House._meta.constraints)
