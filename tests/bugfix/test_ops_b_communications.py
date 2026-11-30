from datetime import date, time, timedelta

import pytest
from django.utils import timezone

from communications.models import Announcement, Circular, Message, PTMBooking, PTMEvent, PTMSlot, SMSLog
from .ops_b_helpers import link_parent, make_student

URL = '/communications/'


def _event(org, **kw):
    d = dict(organization=org, name='PTM', date=date.today() + timedelta(days=3), start_time=time(9), end_time=time(12))
    d.update(kw)
    return PTMEvent.all_objects.create(**d)


def _slot(event, teacher, start=time(9), end=time(9, 15)):
    return PTMSlot.objects.create(event=event, teacher=teacher, start_time=start, end_time=end)


@pytest.mark.django_db
def test_ptm_cancel_complete_noshow_attendance(org_a, make_client):
    parent = make_client(org_a, 'parent')
    teacher = make_client(org_a, 'school_staff')
    admin = make_client(org_a, 'school_admin')
    stu = make_student(org_a)
    link_parent(parent, org_a, stu)
    ev = _event(org_a)
    slots = [_slot(ev, teacher.user, time(9, i * 15), time(9, i * 15 + 14)) for i in range(4)]

    r = parent.post(URL + 'ptm-bookings/', {'slot': str(slots[0].id), 'student': str(stu.id)}, format='json')
    assert r.status_code == 201, r.content
    slots[0].refresh_from_db()
    assert slots[0].is_available is False
    # double booking -> 400, not 500
    r2 = parent.post(URL + 'ptm-bookings/', {'slot': str(slots[0].id), 'student': str(stu.id)}, format='json')
    assert r2.status_code == 400
    bid = r.json()['id']

    # cancel frees the slot
    assert parent.post(f'{URL}ptm-bookings/{bid}/cancel/').status_code == 200
    slots[0].refresh_from_db()
    assert slots[0].is_available is True
    # and it can be re-booked
    r = parent.post(URL + 'ptm-bookings/', {'slot': str(slots[0].id), 'student': str(stu.id)}, format='json')
    assert r.status_code == 201, r.content
    bid = r.json()['id']
    assert teacher.post(f'{URL}ptm-bookings/{bid}/mark_attendance/', {'attended': True}, format='json').status_code == 200
    assert teacher.post(f'{URL}ptm-bookings/{bid}/mark_completed/').status_code == 200
    assert PTMBooking.objects.get(pk=bid).status == 'completed'

    r = parent.post(URL + 'ptm-bookings/', {'slot': str(slots[1].id), 'student': str(stu.id)}, format='json')
    bid2 = r.json()['id']
    assert teacher.post(f'{URL}ptm-bookings/{bid2}/mark_no_show/').status_code == 200
    # non-teacher cannot complete
    r = parent.post(URL + 'ptm-bookings/', {'slot': str(slots[2].id), 'student': str(stu.id)}, format='json')
    assert parent.post(f'{URL}ptm-bookings/{r.json()["id"]}/mark_completed/').status_code == 403


@pytest.mark.django_db
def test_booking_only_for_own_child_and_school(org_a, org_b, make_client):
    parent = make_client(org_a, 'parent')
    teacher = make_client(org_a, 'school_staff')
    mine = make_student(org_a)
    other = make_student(org_a)
    foreign = make_student(org_b)
    link_parent(parent, org_a, mine)
    ev = _event(org_a)
    slot = _slot(ev, teacher.user)
    for s in (other, foreign):
        r = parent.post(URL + 'ptm-bookings/', {'slot': str(slot.id), 'student': str(s.id)}, format='json')
        assert r.status_code == 400, r.content
    # student cannot book, status not writable
    stu_client = make_client(org_a, 'student')
    assert stu_client.post(URL + 'ptm-bookings/', {'slot': str(slot.id), 'student': str(mine.id)}, format='json').status_code in (400, 403)
    r = parent.post(URL + 'ptm-bookings/', {'slot': str(slot.id), 'student': str(mine.id), 'status': 'completed'}, format='json')
    assert r.status_code == 201
    assert r.json()['status'] == 'booked'


@pytest.mark.django_db
def test_slot_crud_and_bulk_create_roles(org_a, make_client):
    ev = _event(org_a)
    teacher = make_client(org_a, 'school_staff')
    payload = {'event': str(ev.id), 'teacher': teacher.user.id, 'start_time': '09:00:00',
               'end_time': '10:00:00', 'slot_duration': 15}
    for role in ('parent', 'student'):
        c = make_client(org_a, role)
        assert c.post(URL + 'ptm-slots/bulk_create/', payload, format='json').status_code == 403
        assert c.post(URL + 'ptm-slots/', {'event': str(ev.id), 'teacher': teacher.user.id,
                                           'start_time': '09:00', 'end_time': '09:15'}, format='json').status_code == 403
    r = teacher.post(URL + 'ptm-slots/bulk_create/', payload, format='json')
    assert r.status_code == 201
    assert len(r.json()['slots']) == 4
    assert teacher.post(URL + 'ptm-slots/bulk_create/', payload, format='json').json()['slots'] == []
    # teacher cannot create for someone else
    other = make_client(org_a, 'school_staff')
    p2 = {**payload, 'teacher': other.user.id}
    assert teacher.post(URL + 'ptm-slots/bulk_create/', p2, format='json').status_code == 403


@pytest.mark.django_db
@pytest.mark.parametrize('dur', [0, -5])
def test_bulk_slots_bad_duration(org_a, make_client, dur):
    ev = _event(org_a)
    admin = make_client(org_a, 'school_admin')
    teacher = make_client(org_a, 'school_staff')
    r = admin.post(URL + 'ptm-slots/bulk_create/', {'event': str(ev.id), 'teacher': teacher.user.id,
                   'start_time': '09:00:00', 'end_time': '10:00:00', 'slot_duration': dur}, format='json')
    assert r.status_code == 400


@pytest.mark.django_db
def test_cross_tenant_messaging_and_isolation(org_a, org_b, make_client):
    a = make_client(org_a, 'parent')
    b = make_client(org_b, 'school_staff')
    r = a.post(URL + 'messages/', {'recipient': b.user.id, 'subject': 's', 'content': 'c'}, format='json')
    assert r.status_code == 400
    a2 = make_client(org_a, 'school_staff')
    r = a.post(URL + 'messages/', {'recipient': a2.user.id, 'subject': 's', 'content': 'c'}, format='json')
    assert r.status_code == 201, r.content

    admin_a = make_client(org_a, 'school_admin')
    admin_b = make_client(org_b, 'school_admin')
    ann = admin_b.post(URL + 'announcements/', {'title': 'T', 'content': 'C'}, format='json')
    assert ann.status_code == 201, ann.content
    assert Announcement.all_objects.get(pk=ann.json()['id']).organization_id == org_b.id
    lst = admin_a.get(URL + 'announcements/').json()
    rows = lst['results'] if isinstance(lst, dict) else lst
    assert rows == []
    assert admin_a.get(f'{URL}announcements/{ann.json()["id"]}/').status_code == 404
    ev = _event(org_b)
    rows = admin_a.get(URL + 'ptm-events/').json()
    rows = rows['results'] if isinstance(rows, dict) else rows
    assert rows == []
    assert admin_a.get(f'{URL}ptm-events/{ev.id}/').status_code == 404
    # sms logs
    SMSLog.all_objects.create(organization=org_b, recipient_phone='1', message='m')
    rows = admin_a.get(URL + 'sms-logs/').json()
    rows = rows['results'] if isinstance(rows, dict) else rows
    assert rows == []


@pytest.mark.django_db
def test_write_matrix_is_role_based(org_a, make_client):
    # school_admin WITHOUT is_staff can write; staff with is_staff=True cannot
    admin = make_client(org_a, 'school_admin', is_staff=False)
    assert admin.post(URL + 'announcements/', {'title': 'T', 'content': 'C'}, format='json').status_code == 201
    teacher = make_client(org_a, 'school_staff', is_staff=True)
    assert teacher.post(URL + 'announcements/', {'title': 'T', 'content': 'C'}, format='json').status_code == 403
    assert teacher.get(URL + 'sms-logs/').status_code == 403
    assert admin.get(URL + 'sms-logs/').status_code == 200


@pytest.mark.django_db
def test_feature_gate_not_dropped(org_a, make_client):
    from tenants.models import Subscription, SubscriptionPlan
    plan = SubscriptionPlan.objects.create(name='basic', slug='basic', price=0, features={'communications': False})
    Subscription.objects.create(organization=org_a, plan=plan, start_date=date.today(), end_date=date.today() + timedelta(days=30))
    admin = make_client(org_a, 'school_admin')
    for path in ('announcements/', 'circulars/', 'ptm-events/', 'messages/', 'ptm-slots/'):
        assert admin.get(URL + path).status_code == 403, path
    assert admin.post(URL + 'announcements/', {'title': 'T', 'content': 'C'}, format='json').status_code == 403
