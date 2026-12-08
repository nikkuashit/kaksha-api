"""Accountant fee heads, UDISE RTE source, banner audience roles, house points/deactivation."""
import csv
import io

import pytest

from academics.models import Parent, StudentParent
from compliance.models import StudentStatutoryProfile
from houses.models import House, StudentHouse
from tests.bugfix.money_helpers import make_grade, make_section, make_student, make_year
from welfare.models import StudentCategory

pytestmark = pytest.mark.django_db


# ---- 9. accountant + fee heads ---------------------------------------------
def test_accountant_uses_fee_heads_collection_report_and_receipt_template(org_a, make_client):
    acc = make_client(org_a, 'accountant')
    r = acc.post('/fees/fee-heads/', {'name': 'Lab Kit', 'code': 'LAB1', 'kind': 'custom', 'gst_percent': '18',
                                      'receipt_series': 'LABX'}, format='json')
    assert r.status_code == 201, r.content
    hid = r.json()['id']
    assert acc.patch(f'/fees/fee-heads/{hid}/', {'name': 'Lab'}, format='json').status_code == 200
    assert acc.get('/fees/fee-heads/collection_report/').status_code == 200
    assert acc.get('/fees/receipt-template/').status_code == 200
    assert acc.put('/fees/receipt-template/', {'header_text': 'Hi'}, format='json').status_code == 200
    assert acc.get('/fees/receipt-template/preview/').status_code == 200
    assert acc.post('/fees/fee-heads/assign_structures/', {'fee_head': hid, 'structures': []},
                    format='json').status_code != 403


@pytest.mark.parametrize('role', ['school_staff', 'clerk', 'nurse', 'counsellor', 'parent', 'student'])
def test_other_roles_still_blocked_from_head_writes(org_a, make_client, role):
    c = make_client(org_a, role)
    assert c.post('/fees/fee-heads/', {'name': 'X', 'code': 'XX', 'kind': 'custom'}, format='json').status_code == 403
    assert c.get('/fees/fee-heads/collection_report/').status_code == 403
    assert c.get('/fees/receipt-template/').status_code == 403
    assert c.get('/fees/receipt-template/preview/').status_code == 403


# ---- 10. UDISE RTE honours the welfare tag -----------------------------------
def test_udise_rte_uses_welfare_category(org_a, make_client):
    section = make_section(make_grade(make_year(org_a)))
    plain, welfare_rte, profile_rte = (make_student(org_a, section) for _ in range(3))
    StudentCategory.all_objects.create(organization=org_a, student=welfare_rte, category='rte', is_rte=True,
                                       rte_reference_no='R/1')
    StudentCategory.all_objects.create(organization=org_a, student=plain, category='sibling', is_rte=False)
    StudentStatutoryProfile.all_objects.create(organization=org_a, student=profile_rte, is_rte=True)
    r = make_client(org_a, 'school_admin').get('/compliance/udise/export/?file_format=csv')
    rows = list(csv.reader(io.StringIO(r.content.decode('utf-8-sig'))))
    col = rows[0].index('RTE Admission (Y/N)')
    by_name = {row[0]: row[col] for row in rows[1:]}
    assert by_name[welfare_rte.full_name.strip()] == 'Y'
    assert by_name[profile_rte.full_name.strip()] == 'Y'
    assert by_name[plain.full_name.strip()] == 'N'


# ---- 11. banner audience roles ------------------------------------------------
@pytest.mark.parametrize('role', ['counsellor', 'clerk', 'accountant', 'nurse', 'school_admin', 'school_staff',
                                  'parent', 'student', 'driver'])
def test_banner_can_target_every_role(org_a, make_client, role):
    r = make_client(org_a, 'school_admin').post(
        '/report-tools/banners/', {'message': 'x', 'level': 'info', 'audience_roles': [role]}, format='json')
    assert r.status_code == 201, r.content


def test_banner_rejects_unknown_role(org_a, make_client):
    r = make_client(org_a, 'school_admin').post(
        '/report-tools/banners/', {'message': 'x', 'level': 'info', 'audience_roles': ['wizard']}, format='json')
    assert r.status_code == 400


# ---- 12. house points bound + deactivation -------------------------------------
def test_points_are_bounded(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    h = House.all_objects.create(organization=org_a, name='Red', colour='#dc2626')
    for bad in (999999999999, 1001, -1001, 2 ** 40):
        r = admin.post('/houses/points/', {'house': str(h.id), 'points': bad, 'reason': 'x', 'date': '2026-12-01'},
                       format='json')
        assert r.status_code == 400, (bad, r.status_code)
    for ok in (1000, -1000, 5):
        assert admin.post('/houses/points/', {'house': str(h.id), 'points': ok, 'reason': 'x', 'date': '2026-12-01'},
                          format='json').status_code == 201
    r = admin.post('/houses/events/', {'name': 'E', 'event_type': 'sports', 'date': '2026-12-05',
                                       'points_scheme': {'1': 10 ** 9}, 'participation_points': 0}, format='json')
    assert r.status_code == 400
    r = admin.post('/houses/events/', {'name': 'E', 'event_type': 'sports', 'date': '2026-12-05',
                                       'points_scheme': {'1': 5}, 'participation_points': 10 ** 9}, format='json')
    assert r.status_code == 400


@pytest.fixture
def two_houses(org_a):
    red = House.all_objects.create(organization=org_a, name='Red', colour='#dc2626')
    blue = House.all_objects.create(organization=org_a, name='Blue', colour='#2563eb')
    section = make_section(make_grade(make_year(org_a)))
    kids = [make_student(org_a, section) for _ in range(3)]
    for k in kids:
        StudentHouse.all_objects.create(organization=org_a, student=k, house=red)
    return red, blue, kids


def test_deactivate_house_with_members_is_blocked(org_a, make_client, two_houses):
    red, blue, kids = two_houses
    admin = make_client(org_a, 'school_admin')
    r = admin.delete(f'/houses/houses/{red.id}/')
    assert r.status_code == 409 and r.json()['member_count'] == 3 and 'reassign_to' in r.json()['error']
    r = admin.patch(f'/houses/houses/{red.id}/', {'is_active': False}, format='json')
    assert r.status_code == 409
    red.refresh_from_db()
    assert red.is_active and StudentHouse.all_objects.filter(house=red).count() == 3


def test_deactivate_with_reassign(org_a, make_client, two_houses):
    red, blue, kids = two_houses
    admin = make_client(org_a, 'school_admin')
    assert admin.delete(f'/houses/houses/{red.id}/?reassign_to={red.id}').status_code == 400  # not itself
    assert admin.delete(f'/houses/houses/{red.id}/?reassign_to=junk').status_code == 400
    assert admin.delete(f'/houses/houses/{red.id}/?reassign_to={blue.id}').status_code == 204
    red.refresh_from_db()
    assert not red.is_active
    assert StudentHouse.all_objects.filter(house=blue).count() == 3


def test_deactivate_with_unassign_and_empty_house(org_a, make_client, two_houses):
    red, blue, kids = two_houses
    admin = make_client(org_a, 'school_admin')
    assert admin.delete(f'/houses/houses/{blue.id}/').status_code == 204  # empty: no decision needed
    r = admin.patch(f'/houses/houses/{red.id}/', {'is_active': False, 'unassign': True}, format='json')
    assert r.status_code == 200 and r.json()['is_active'] is False
    assert not StudentHouse.all_objects.filter(house=red).exists()
