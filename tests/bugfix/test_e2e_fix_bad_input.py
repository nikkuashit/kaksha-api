"""Garbage ids / dates / filter values must give 400 (or 404), never 500."""
import pytest

from houses.models import House
from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db

GET_CASES = [
    '/conduct/entries/?student=not-a-uuid', '/conduct/entries/?date_from=garbage', '/conduct/entries/?date_to=zz',
    '/compliance/udise/validate/?section=zzz', '/compliance/udise/export/?grade=zzz',
    '/compliance/certificates/?student=x', '/compliance/certificates/?academic_year=x',
    '/compliance/certificates/dues-check/?student=x', '/compliance/certificates/series/?academic_year=x',
    '/compliance/co-scholastic/?student=x', '/compliance/co-scholastic/?academic_year=x',
    '/welfare/student-categories/?student=x', '/welfare/awards/?student=x', '/welfare/awards/?scholarship=x',
    '/welfare/reports/summary/?academic_year=x',
    '/houses/memberships/?house=x', '/houses/memberships/?section=x', '/houses/memberships/unassigned/?section=x',
    '/houses/points/?house=x', '/houses/points/?from_date=x', '/houses/houses/leaderboard/?from_date=x',
    '/fees/fee-heads/collection_report/?from_date=garbage', '/fees/fee-heads/collection_report/?academic_year=garbage',
]


@pytest.mark.parametrize('url', GET_CASES)
def test_garbage_query_params_are_client_errors(org_a, make_client, url):
    r = make_client(org_a, 'school_admin').get(url)
    assert r.status_code in (400, 404), (url, r.status_code, r.content[:200])


@pytest.fixture
def house_event(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    House.all_objects.create(organization=org_a, name='Red', colour='#dc2626')
    ev = admin.post('/houses/events/', {'name': 'Race', 'event_type': 'sports', 'date': '2026-12-05',
                                        'points_scheme': {'1': 10}, 'participation_points': 0}, format='json')
    return admin, ev.json()['id']


def test_house_posts_with_junk_ids(org_a, house_event):
    admin, eid = house_event
    house = House.all_objects.get(organization=org_a)
    cases = [
        ('/houses/memberships/assign/', {'house': str(house.id), 'students': ['junk']}),
        ('/houses/memberships/assign/', {'students': ['junk']}),
        ('/houses/memberships/auto_assign/', {'houses': ['junk']}),
        ('/houses/memberships/auto_assign/', {'section': 'junk'}),
        ('/houses/memberships/auto_assign/', {'houses': 'junk'}),
        (f'/houses/events/{eid}/publish_results/', {'results': [{'student': 'junk', 'position': 1}]}),
        (f'/houses/events/{eid}/publish_results/', {'results': 'junk'}),
        (f'/houses/events/{eid}/publish_results/', {'results': ['junk']}),
        (f'/houses/events/{eid}/add_participants/', {'students': ['junk']}),
    ]
    for url, body in cases:
        r = admin.post(url, body, format='json')
        assert r.status_code in (400, 404), (url, body, r.status_code, r.content[:200])


@pytest.mark.parametrize('body', [
    {'entity': ['x'], 'columns': ['name']},
    {'entity': {'a': 1}, 'columns': ['name']},
    {'entity': 'fee_dues', 'columns': ['balance'], 'filters': {'min_balance': 'nan'}},
    {'entity': 'fee_dues', 'columns': ['balance'], 'filters': {'min_balance': '1e999'}},
    {'entity': 'fee_dues', 'columns': ['balance'], 'filters': {'min_balance': 'inf'}},
    {'entity': 'students', 'columns': ['name'], 'filters': 'junk'},
    {'entity': 'students', 'columns': 'name'},
    {'entity': 'students', 'columns': [['x']]},
])
def test_custom_list_preview_garbage(org_a, make_client, body):
    r = make_client(org_a, 'school_admin').post('/report-tools/custom-lists/preview/', body, format='json')
    assert r.status_code == 400, (body, r.status_code, r.content[:200])


def test_django_validation_error_maps_to_400():
    from django.core.exceptions import ValidationError
    from kaksha.exception_handler import api_exception_handler
    r = api_exception_handler(ValidationError('bad uuid'), {'request': None})
    assert r.status_code == 400
