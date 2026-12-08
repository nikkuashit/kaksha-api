"""Houses: CRUD, assignment (bulk + balanced auto), points ledger, events, leaderboard, parent view."""
from datetime import date

import pytest

from houses import services
from houses.models import House, HousePointEntry, StudentHouse
from tests.bugfix.money_helpers import link_parent, make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db


def mk_house(org, name, colour='#dc2626'):
    return House.all_objects.create(organization=org, name=name, colour=colour)


@pytest.fixture
def class_students(org_a):
    section = make_section(make_grade(make_year(org_a), 5))
    out = []
    for i in range(12):
        s = make_student(org_a, section)
        s.gender = 'male' if i % 2 == 0 else 'female'
        s.save()
        out.append(s)
    return out


def test_house_crud_validation_and_soft_delete(org_a, make_client):
    admin = make_client(org_a)
    r = admin.post('/houses/houses/', {'name': 'Red', 'colour': '#ff0000', 'motto': 'Courage'}, format='json')
    assert r.status_code == 201, r.content
    assert admin.post('/houses/houses/', {'name': 'red', 'colour': '#ff0000'}, format='json').status_code == 400
    assert admin.post('/houses/houses/', {'name': 'Bad', 'colour': 'red'}, format='json').status_code == 400
    assert make_client(org_a, 'school_staff').post('/houses/houses/', {'name': 'Z'}, format='json').status_code == 403
    assert admin.delete(f"/houses/houses/{r.json()['id']}/").status_code == 204
    assert House.all_objects.get(pk=r.json()['id']).is_active is False


def test_house_tenant_isolation(org_a, org_b, make_client):
    hb = mk_house(org_b, 'Blue')
    a = make_client(org_a)
    assert a.get(f'/houses/houses/{hb.id}/').status_code == 404
    assert a.get('/houses/houses/').json().get('results', []) == []
    s = make_student(org_a)
    assert a.post('/houses/memberships/assign/', {'house': str(hb.id), 'students': [str(s.id)]},
                  format='json').status_code == 404
    assert a.get('/houses/houses/leaderboard/').json()['results'] == []


def test_bulk_assign_move_and_unassign_ignore_other_school(org_a, org_b, make_client, class_students):
    admin = make_client(org_a)
    red, blue = mk_house(org_a, 'Red'), mk_house(org_a, 'Blue')
    foreign = make_student(org_b)
    ids = [str(s.id) for s in class_students[:3]] + [str(foreign.id)]
    r = admin.post('/houses/memberships/assign/', {'house': str(red.id), 'students': ids}, format='json')
    assert r.json()['assigned'] == 3
    admin.post('/houses/memberships/assign/', {'house': str(blue.id), 'students': ids[:1]}, format='json')
    assert StudentHouse.all_objects.get(student=class_students[0]).house_id == blue.id
    assert not StudentHouse.all_objects.filter(student=foreign).exists()
    assert admin.post('/houses/memberships/unassign/', {'students': ids[:2]}, format='json').json()['unassigned'] == 2


def test_auto_assign_balanced_by_gender_preview_and_seed(org_a, make_client, class_students):
    admin = make_client(org_a)
    for n in ('Red', 'Blue', 'Green'):
        mk_house(org_a, n)
    r = admin.post('/houses/memberships/auto_assign/', {'preview': True, 'seed': 1}, format='json').json()
    assert r['preview'] is True and r['assigned'] == 0 and not StudentHouse.all_objects.exists()
    assert sorted(r['distribution'].values()) == [4, 4, 4]
    r = admin.post('/houses/memberships/auto_assign/', {'seed': 1}, format='json').json()
    assert r['assigned'] == 12
    for house in House.all_objects.all():
        members = StudentHouse.all_objects.filter(house=house).select_related('student')
        assert members.count() == 4
        assert sorted(m.student.gender for m in members) == ['female', 'female', 'male', 'male']
    # second run only touches unassigned students (none left) and keeps existing members
    assert admin.post('/houses/memberships/auto_assign/', {}, format='json').json()['assigned'] == 0


def test_auto_assign_respects_existing_members(org_a, class_students):
    red, blue = mk_house(org_a, 'Red'), mk_house(org_a, 'Blue')
    for s in class_students[:4]:
        StudentHouse.all_objects.create(organization=org_a, student=s, house=red)
    plan = services.auto_assign(org_a, class_students[4:], [red, blue], seed=3, by_gender=False)
    counts = {red.id: 4, blue.id: 0}
    for _, h in plan:
        counts[h.id] += 1
    assert abs(counts[red.id] - counts[blue.id]) <= 1


def test_auto_assign_needs_a_house(org_a, make_client, class_students):
    assert make_client(org_a).post('/houses/memberships/auto_assign/', {}, format='json').status_code == 400


def test_points_ledger_leaderboard_and_ties(org_a, make_client):
    admin, staff = make_client(org_a), make_client(org_a, 'school_staff')
    red, blue, green = mk_house(org_a, 'Red'), mk_house(org_a, 'Blue'), mk_house(org_a, 'Green')
    assert staff.post('/houses/points/', {'house': str(red.id), 'points': 10, 'reason': 'Cleanliness',
                                          'date': '2026-12-01'}, format='json').status_code == 201
    admin.post('/houses/points/', {'house': str(blue.id), 'points': 10, 'reason': 'Debate', 'date': '2026-12-02'}, format='json')
    admin.post('/houses/points/', {'house': str(green.id), 'points': -3, 'reason': 'Late', 'date': '2026-12-02'}, format='json')
    assert admin.post('/houses/points/', {'house': str(red.id), 'points': 0, 'reason': 'x', 'date': '2026-12-02'},
                      format='json').status_code == 400
    rows = admin.get('/houses/houses/leaderboard/').json()['results']
    assert [(r['name'], r['points'], r['rank']) for r in rows] == [('Blue', 10, 1), ('Red', 10, 1), ('Green', -3, 3)]
    ranged = admin.get('/houses/houses/leaderboard/?from_date=2026-12-02').json()['results']
    assert next(r for r in ranged if r['name'] == 'Red')['points'] == 0


def test_event_results_award_points_idempotently(org_a, make_client, class_students):
    admin = make_client(org_a)
    red, blue = mk_house(org_a, 'Red'), mk_house(org_a, 'Blue')
    a, b, c, d = class_students[:4]
    for s, h in ((a, red), (b, blue), (c, blue)):
        StudentHouse.all_objects.create(organization=org_a, student=s, house=h)
    ev = admin.post('/houses/events/', {'name': '100m Race', 'event_type': 'sports', 'date': '2026-12-05',
                                        'points_scheme': {'1': 10, '2': 6, '3': 3}, 'participation_points': 1},
                    format='json')
    assert ev.status_code == 201, ev.content
    eid = ev.json()['id']
    admin.post(f'/houses/events/{eid}/add_participants/', {'students': [str(s.id) for s in (a, b, c, d)]}, format='json')
    body = {'results': [{'student': str(a.id), 'position': 1}, {'student': str(b.id), 'position': 2}]}
    out = admin.post(f'/houses/events/{eid}/publish_results/', body, format='json').json()
    assert out['total_points'] == 10 + 6 + 1  # c participates (blue +1); d has no house
    assert out['students_without_house'] == [str(d.id)]
    again = admin.post(f'/houses/events/{eid}/publish_results/', {}, format='json').json()
    assert again['total_points'] == 17 and HousePointEntry.all_objects.filter(event_id=eid).count() == 3
    board = admin.get('/houses/houses/leaderboard/').json()['results']
    assert [(r['name'], r['points']) for r in board] == [('Red', 10), ('Blue', 7)]
    entry = HousePointEntry.all_objects.filter(event_id=eid).first()
    assert admin.delete(f'/houses/points/{entry.id}/').status_code == 400  # event rows via the event only


def test_event_rejects_bad_scheme_and_foreign_participants(org_a, org_b, make_client):
    admin = make_client(org_a)
    assert admin.post('/houses/events/', {'name': 'E', 'date': '2026-12-05', 'points_scheme': {'first': 5}},
                      format='json').status_code == 400
    ev = admin.post('/houses/events/', {'name': 'E', 'date': '2026-12-05'}, format='json').json()
    foreign = make_student(org_b)
    assert admin.post(f"/houses/events/{ev['id']}/add_participants/", {'students': [str(foreign.id)]},
                      format='json').json()['added'] == 0
    assert admin.post(f"/houses/events/{ev['id']}/publish_results/", {'results': [{'student': 'x', 'position': 'a'}]},
                      format='json').status_code == 400


def test_events_and_points_hidden_from_parents_and_other_schools(org_a, org_b, make_client):
    admin_a, parent = make_client(org_a), make_client(org_a, 'parent')
    ev = admin_a.post('/houses/events/', {'name': 'E', 'date': '2026-12-05'}, format='json').json()
    assert parent.get('/houses/events/').status_code == 403
    assert parent.get('/houses/points/').status_code == 403
    assert make_client(org_b).get(f"/houses/events/{ev['id']}/").status_code == 404


def test_my_house_for_parent_and_student(org_a, org_b, make_client):
    red = mk_house(org_a, 'Red', '#ff0000')
    kid = make_student(org_a)
    other = make_student(org_a)
    StudentHouse.all_objects.create(organization=org_a, student=kid, house=red)
    StudentHouse.all_objects.create(organization=org_a, student=other, house=red)
    HousePointEntry.all_objects.create(organization=org_a, house=red, points=12, reason='Quiz', date=date.today())
    parent = make_client(org_a, 'parent')
    link_parent(org_a, parent.profile, kid)
    body = parent.get('/houses/houses/my/').json()
    assert len(body['children']) == 1  # only own child
    h = body['children'][0]['house']
    assert h['name'] == 'Red' and h['points'] == 12 and h['rank'] == 1
    assert body['children'][0]['recent_points'][0]['reason'] == 'Quiz'
    kid_client = make_client(org_a, 'student')
    kid.user_profile = kid_client.profile
    kid.save()
    assert make_client(org_b, 'parent').get('/houses/houses/my/').json()['children'] == []
    assert kid_client.get('/houses/houses/my/').json()['children'][0]['house']['name'] == 'Red'
    assert parent.post('/houses/houses/', {'name': 'Hack'}, format='json').status_code == 403
    assert parent.get('/houses/memberships/').status_code == 403
