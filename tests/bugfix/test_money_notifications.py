"""Notifications: device registration/topics, push targeting, bus prefs, WhatsApp, SMS."""
import hashlib
import hmac
import json
import logging
from unittest import mock

import pytest

from notifications.models import (
    BusNotificationPreference, DeviceToken, NotificationBatch, NotificationTemplate,
    WhatsAppMessage, WhatsAppTemplate,
)
from notifications.sms_service import SMSService
from tests.bugfix.money_helpers import link_parent, make_grade, make_section, make_student, make_year

pytestmark = pytest.mark.django_db


def results(resp):
    data = resp.json()
    return data['results'] if isinstance(data, dict) and 'results' in data else data


def child_in_section(org):
    section = make_section(make_grade(make_year(org)))
    return make_student(org, section), section


@pytest.fixture
def fcm():
    with mock.patch('notifications.views.FCMService') as m:
        m.is_available.return_value = True
        m.subscribe_to_topic.return_value = {'success_count': 1, 'failure_count': 0}
        m.unsubscribe_from_topic.return_value = {'success_count': 1, 'failure_count': 0}
        m.send_to_multiple_devices.return_value = {'success_count': 1, 'failure_count': 0}
        m.send_to_topic.return_value = {'success': True}
        yield m


def register(client, token='tok-1'):
    return client.post('/notifications/devices/register/', {'token': token, 'platform': 'android'}, format='json')


# ---- device registration / topics ------------------------------------------

def test_parent_device_register_subscribes_class_topics(org_a, make_client, fcm):
    parent = make_client(org_a, 'parent')
    kid, section = child_in_section(org_a)
    link_parent(org_a, parent.profile, kid)
    r = register(parent)
    assert r.status_code == 201, r.content
    topics = DeviceToken.objects.get(token='tok-1').subscribed_topics
    assert 'all_parents' in topics and f'class_{section.id}' in topics
    # FCM topics are namespaced by school
    called = {c.args[1] for c in fcm.subscribe_to_topic.call_args_list}
    assert f'school-a__class_{section.id}' in called


def test_parent_register_without_fcm_or_children(org_a, make_client):
    parent = make_client(org_a, 'parent')
    assert register(parent, 'tok-x').status_code == 201


def test_parent_cannot_subscribe_staff_admin_or_other_class(org_a, make_client, fcm):
    parent = make_client(org_a, 'parent')
    kid, section = child_in_section(org_a)
    link_parent(org_a, parent.profile, kid)
    register(parent)
    _, other_section = child_in_section(org_a)
    for topic in ('staff', 'admin', f'class_{other_section.id}'):
        r = parent.post('/notifications/devices/topic/', {'topic': topic, 'action': 'subscribe'}, format='json')
        assert r.status_code == 403, topic
    r = parent.post('/notifications/devices/topic/', {'topic': 'all_parents', 'action': 'subscribe'}, format='json')
    assert r.status_code == 200
    r = parent.post('/notifications/devices/topic/', {'topic': f'class_{section.id}'}, format='json')
    assert r.status_code == 200
    r = parent.post('/notifications/devices/topic/', {'topic': 'bad topic!'}, format='json')
    assert r.status_code == 400


# ---- push ---------------------------------------------------------------------

def make_parent_device(org, make_client, kid, token):
    p = make_client(org, 'parent')
    link_parent(org, p.profile, kid)
    DeviceToken.objects.create(user=p.user, token=token)
    return p


def test_push_by_role_only_own_school(org_a, org_b, make_client, fcm):
    ka, _ = child_in_section(org_a)
    kb, _ = child_in_section(org_b)
    make_parent_device(org_a, make_client, ka, 'tok-a')
    make_parent_device(org_b, make_client, kb, 'tok-b')
    admin = make_client(org_a, 'school_admin')
    r = admin.post('/notifications/push/send/', {'title': 't', 'body': 'b', 'role': 'parent'}, format='json')
    assert r.status_code == 200, r.content
    sent = fcm.send_to_multiple_devices.call_args.kwargs['device_tokens']
    assert sent == ['tok-a']


def test_push_by_class_works_and_is_scoped(org_a, org_b, make_client, fcm):
    ka, section_a = child_in_section(org_a)
    kb, section_b = child_in_section(org_b)
    make_parent_device(org_a, make_client, ka, 'tok-a')
    make_parent_device(org_b, make_client, kb, 'tok-b')
    admin = make_client(org_a, 'school_admin')
    r = admin.post('/notifications/push/send/', {'title': 't', 'body': 'b', 'class_id': str(section_a.id)}, format='json')
    assert r.status_code == 200, r.content
    assert fcm.send_to_multiple_devices.call_args.kwargs['device_tokens'] == ['tok-a']
    fcm.send_to_multiple_devices.reset_mock()
    r = admin.post('/notifications/push/send/', {'title': 't', 'body': 'b', 'class_id': str(section_b.id)}, format='json')
    assert r.status_code == 200
    fcm.send_to_multiple_devices.assert_not_called()


def test_push_user_ids_and_topic_scoped(org_a, org_b, make_client, fcm):
    admin_a = make_client(org_a, 'school_admin')
    other = make_client(org_b, 'parent')
    DeviceToken.objects.create(user=other.user, token='tok-b')
    r = admin_a.post('/notifications/push/send/', {'title': 't', 'body': 'b', 'user_ids': [other.user.id]}, format='json')
    assert r.status_code == 200
    fcm.send_to_multiple_devices.assert_not_called()
    admin_a.post('/notifications/push/send/', {'title': 't', 'body': 'b', 'topic': 'all_parents'}, format='json')
    assert fcm.send_to_topic.call_args.kwargs['topic'] == 'school-a__all_parents'


def test_push_permissions(org_a, make_client, fcm):
    for role in ('parent', 'school_staff'):
        c = make_client(org_a, role, is_staff=True)
        assert c.post('/notifications/push/send/', {'title': 't', 'body': 'b', 'role': 'parent'}, format='json').status_code == 403
        assert c.get('/notifications/push/stats/').status_code == 403
    assert make_client(org_a, 'school_admin').get('/notifications/push/stats/').status_code == 200


def test_push_stats_scoped(org_a, org_b, make_client):
    DeviceToken.objects.create(user=make_client(org_a, 'parent').user, token='a1')
    DeviceToken.objects.create(user=make_client(org_b, 'parent').user, token='b1')
    DeviceToken.objects.create(user=make_client(org_b, 'parent').user, token='b2')
    assert make_client(org_a, 'school_admin').get('/notifications/push/stats/').json()['total_active_devices'] == 1


# ---- batches/templates ----------------------------------------------------------

def test_batches_and_templates_scoped(org_a, org_b, make_client):
    ba = NotificationBatch.objects.create(organization=org_a, name='a', title='t', body='b', channel='push')
    NotificationBatch.objects.create(organization=org_b, name='b', title='t', body='b', channel='push')
    NotificationTemplate.objects.create(organization=org_b, name='x', slug='x', event_type='announcement', channel='push', body='b')
    admin = make_client(org_a, 'school_admin')
    assert [b['id'] for b in results(admin.get('/notifications/batches/'))] == [str(ba.id)]
    assert results(admin.get('/notifications/templates/')) == []
    # same slug / event in two schools is allowed
    body = {'name': 'x', 'slug': 'x', 'event_type': 'announcement', 'channel': 'push', 'body': 'b'}
    assert admin.post('/notifications/templates/', body, format='json').status_code == 201
    assert admin.post('/notifications/templates/', body, format='json').status_code == 400
    teacher = make_client(org_a, 'school_staff', is_staff=True)
    assert teacher.get('/notifications/batches/').status_code == 403
    assert teacher.get('/notifications/templates/').status_code == 403


# ---- bus preferences ------------------------------------------------------------

def test_bus_pref_only_own_children(org_a, make_client):
    parent = make_client(org_a, 'parent')
    kid, _ = child_in_section(org_a)
    other, _ = child_in_section(org_a)
    link_parent(org_a, parent.profile, kid)
    r = parent.post('/notifications/bus-preferences/', {'student': str(other.id)}, format='json')
    assert r.status_code == 400
    assert not BusNotificationPreference.objects.exists()
    r = parent.post('/notifications/bus-preferences/', {'student': str(kid.id)}, format='json')
    assert r.status_code == 201, r.content
    # set_for_student: own child ok, other child 403, no crash
    r = parent.post('/notifications/bus-preferences/set_for_student/', {'student': str(other.id)}, format='json')
    assert r.status_code == 403
    r = parent.post('/notifications/bus-preferences/set_for_student/',
                    {'student': str(kid.id), 'notify_on_arrival': False}, format='json')
    assert r.status_code == 200, r.content


def test_bus_pref_cross_school_student(org_a, org_b, make_client):
    parent = make_client(org_a, 'school_staff')
    foreign, _ = child_in_section(org_b)
    r = parent.post('/notifications/bus-preferences/set_for_student/', {'student': str(foreign.id)}, format='json')
    assert r.status_code == 404


def test_bus_pref_list_not_leaking_via_is_staff(org_a, make_client):
    kid, _ = child_in_section(org_a)
    p1 = make_client(org_a, 'parent')
    p2 = make_client(org_a, 'parent', is_staff=True)
    BusNotificationPreference.objects.create(user=p1.user, student=kid)
    assert results(p2.get('/notifications/bus-preferences/')) == []


# ---- WhatsApp ---------------------------------------------------------------------

WA_SECRET = 'wa-secret'


def wa_post(client, payload, secret=WA_SECRET, signature=None):
    body = json.dumps(payload).encode()
    headers = {}
    if signature is None and secret is not None:
        signature = 'sha256=' + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if signature is not None:
        headers['HTTP_X_HUB_SIGNATURE_256'] = signature
    return client.generic('POST', '/notifications/whatsapp/webhook/', body, content_type='application/json', **headers)


def status_event(msg_id, status):
    return {'entry': [{'changes': [{'value': {'statuses': [{'id': msg_id, 'status': status}]}}]}]}


def make_wa_message(org, status='read', mid='wamid.1'):
    return WhatsAppMessage.objects.create(organization=org, recipient_phone='919876543210',
                                          status=status, whatsapp_message_id=mid)


def test_whatsapp_webhook_requires_signature(anon_client, org_a, settings):
    settings.WHATSAPP_APP_SECRET = WA_SECRET
    msg = make_wa_message(org_a, status='sent')
    assert wa_post(anon_client, status_event('wamid.1', 'delivered'), secret=None).status_code == 403
    assert wa_post(anon_client, status_event('wamid.1', 'delivered'), signature='sha256=bad').status_code == 403
    msg.refresh_from_db()
    assert msg.status == 'sent'
    assert wa_post(anon_client, status_event('wamid.1', 'delivered')).status_code == 200
    msg.refresh_from_db()
    assert msg.status == 'delivered'


def test_whatsapp_webhook_fails_closed_without_app_secret(anon_client, org_a, settings):
    settings.WHATSAPP_APP_SECRET = ''
    msg = make_wa_message(org_a, status='sent')
    r = wa_post(anon_client, status_event('wamid.1', 'delivered'), secret='')
    assert r.status_code == 403
    msg.refresh_from_db()
    assert msg.status == 'sent'


def test_whatsapp_status_never_downgrades(anon_client, org_a, settings):
    settings.WHATSAPP_APP_SECRET = WA_SECRET
    msg = make_wa_message(org_a, status='read')
    for st in ('sent', 'delivered', 'failed'):
        assert wa_post(anon_client, status_event('wamid.1', st)).status_code == 200
    msg.refresh_from_db()
    assert msg.status == 'read'


def test_whatsapp_verify_token_fails_closed(anon_client, settings):
    settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN = ''
    r = anon_client.get('/notifications/whatsapp/webhook/', {'hub.mode': 'subscribe', 'hub.verify_token': '', 'hub.challenge': 'x'})
    assert r.status_code == 403
    r = anon_client.get('/notifications/whatsapp/webhook/', {'hub.mode': 'subscribe', 'hub.challenge': 'x'})
    assert r.status_code == 403
    settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN = 'tok'
    r = anon_client.get('/notifications/whatsapp/webhook/', {'hub.mode': 'subscribe', 'hub.verify_token': 'tok', 'hub.challenge': 'abc'})
    assert r.status_code == 200 and r.content == b'abc'
    r = anon_client.get('/notifications/whatsapp/webhook/', {'hub.mode': 'subscribe', 'hub.verify_token': 'nope', 'hub.challenge': 'abc'})
    assert r.status_code == 403


def test_whatsapp_webhook_error_hides_internals(anon_client, org_a, settings):
    settings.WHATSAPP_APP_SECRET = WA_SECRET
    with mock.patch('notifications.whatsapp_views.whatsapp_service.parse_webhook_notification',
                    side_effect=RuntimeError('db password leaked')):
        r = wa_post(anon_client, status_event('x', 'sent'))
    assert r.status_code == 500 and 'leaked' not in r.content.decode()


def test_whatsapp_messages_templates_stats_scoped(org_a, org_b, make_client):
    make_wa_message(org_a, mid='a1')
    make_wa_message(org_b, mid='b1')
    make_wa_message(org_b, mid='b2')
    WhatsAppTemplate.objects.create(organization=org_b, name='t', body='b')
    admin = make_client(org_a, 'school_admin')
    assert len(results(admin.get('/notifications/whatsapp/messages/'))) == 1
    assert admin.get('/notifications/whatsapp/messages/stats/').json()['total_messages'] == 1
    assert results(admin.get('/notifications/whatsapp/templates/')) == []
    b_msg = WhatsAppMessage.all_objects.get(whatsapp_message_id='b1')
    assert admin.get(f'/notifications/whatsapp/messages/{b_msg.id}/').status_code == 404
    teacher = make_client(org_a, 'school_staff', is_staff=True)
    assert teacher.get('/notifications/whatsapp/messages/').status_code == 403
    # same template name in both schools
    assert admin.post('/notifications/whatsapp/templates/', {'name': 't', 'body': 'b'}, format='json').status_code == 201


def test_whatsapp_send_template_scoped_and_phone_validated(org_a, org_b, make_client):
    own = WhatsAppTemplate.objects.create(organization=org_a, name='own', body='b', status='approved')
    foreign = WhatsAppTemplate.objects.create(organization=org_b, name='foreign', body='b', status='approved')
    admin = make_client(org_a, 'school_admin')
    url = '/notifications/whatsapp/send/template/'
    assert admin.post(url, {'template_id': str(foreign.id), 'recipient_phone': '919876543210'}, format='json').status_code == 400
    assert admin.post(url, {'template_id': str(own.id), 'recipient_phone': 'abc'}, format='json').status_code == 400
    assert admin.post(url, {'template_id': str(own.id), 'recipient_phone': '123'}, format='json').status_code == 400
    with mock.patch('notifications.whatsapp_views.whatsapp_service') as svc:
        svc.send_template_message.return_value = {'success': True, 'message_id': 'wamid.9', 'response': {}}
        r = admin.post(url, {'template_id': str(own.id), 'recipient_phone': '+91 98765-43210'}, format='json')
    assert r.status_code == 200, r.content
    msg = WhatsAppMessage.all_objects.get(whatsapp_message_id='wamid.9')
    assert msg.organization_id == org_a.id and msg.recipient_phone == '919876543210'


# ---- SMS --------------------------------------------------------------------------

def test_sms_logs_never_contain_password(caplog, capsys):
    caplog.set_level(logging.DEBUG)
    svc = SMSService()
    r = svc.send_credentials('+911234567890', 'user1', 'S3cretPassw0rd!', 'Asha')
    svc.enabled = True
    svc.send_credentials('+911234567890', 'user1', 'S3cretPassw0rd!', 'Asha')
    assert 'S3cretPassw0rd!' not in caplog.text
    assert 'S3cretPassw0rd!' not in capsys.readouterr().out
    assert 'S3cretPassw0rd!' not in json.dumps(r)
