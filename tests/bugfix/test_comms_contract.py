"""Web-contract endpoints for communications: SMS/email send, stats, acknowledgments, threads."""
from unittest import mock

import pytest

from communications.models import (
    Announcement, Circular, CircularAcknowledgment, EmailLog, Message, SMSLog,
)

URL = '/communications/'


def _circular(org, admin, published=True):
    return Circular.all_objects.create(
        organization=org, title='C', content='x', category='academic',
        target_audience='all', is_published=published, created_by=admin.user,
    )


@pytest.mark.django_db
def test_send_single_sms_and_email_admin_only_no_provider(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    with mock.patch('smtplib.SMTP') as smtp, mock.patch('django.core.mail.send_mail') as sm, \
            mock.patch('requests.post') as rp:
        r = admin.post(URL + 'sms-logs/send/', {'recipient_phone': '+911234567890', 'message': 'hi'}, format='json')
        assert r.status_code == 201, r.content
        assert r.json()['recipient_phone'] == '+911234567890' and r.json()['status'] == 'sent'
        r = admin.post(URL + 'email-logs/send/',
                       {'recipient_email': 'a@b.com', 'subject': 'S', 'body': 'B'}, format='json')
        assert r.status_code == 201, r.content
        assert not smtp.called and not sm.called and not rp.called
    assert SMSLog.all_objects.get().organization == org_a
    assert EmailLog.all_objects.get().organization == org_a
    # validation
    assert admin.post(URL + 'sms-logs/send/', {'message': 'x'}, format='json').status_code == 400
    assert admin.post(URL + 'email-logs/send/', {'recipient_email': 'bad', 'subject': 's', 'body': 'b'},
                      format='json').status_code == 400


@pytest.mark.django_db
@pytest.mark.parametrize('role', ['school_staff', 'parent', 'student'])
def test_non_admin_cannot_send_or_list(org_a, make_client, role):
    c = make_client(org_a, role)
    for path, body in (
        ('sms-logs/send/', {'recipient_phone': '1', 'message': 'x'}),
        ('sms-logs/send_bulk/', {'phone_numbers': ['1'], 'message': 'x'}),
        ('email-logs/send/', {'recipient_email': 'a@b.com', 'subject': 's', 'body': 'b'}),
        ('email-logs/send_bulk/', {'email_addresses': ['a@b.com'], 'subject': 's', 'body': 'b'}),
    ):
        assert c.post(URL + path, body, format='json').status_code == 403, path
    assert c.get(URL + 'sms-logs/').status_code == 403
    assert c.get(URL + 'email-logs/').status_code == 403
    assert SMSLog.all_objects.count() == 0 and EmailLog.all_objects.count() == 0


@pytest.mark.django_db
def test_logs_tenant_isolated(org_a, org_b, make_client):
    a, b = make_client(org_a), make_client(org_b)
    a.post(URL + 'sms-logs/send/', {'recipient_phone': '1', 'message': 'x'}, format='json')
    sid = SMSLog.all_objects.get().id
    assert b.get(URL + 'sms-logs/').json()['count'] == 0
    assert b.get(f'{URL}sms-logs/{sid}/').status_code == 404
    assert a.get(f'{URL}sms-logs/{sid}/').status_code == 200


@pytest.mark.django_db
def test_stats_scoped_and_role_checked(org_a, org_b, make_client):
    a, b = make_client(org_a), make_client(org_b)
    a.post(URL + 'sms-logs/send/', {'recipient_phone': '1', 'message': 'x'}, format='json')
    Announcement.all_objects.create(organization=org_a, title='t', content='c', is_published=True,
                                    created_by=a.user)
    r = a.get(URL + 'stats/')
    assert r.status_code == 200, r.content
    d = r.json()
    assert d['sms']['total'] == 1 and d['sms']['sent'] == 1
    assert d['announcements']['total'] == 1 and d['announcements']['published'] == 1
    assert set(d) == {'announcements', 'circulars', 'messages', 'sms', 'email'}
    db = b.get(URL + 'stats/').json()
    assert db['sms']['total'] == 0 and db['announcements']['total'] == 0
    assert make_client(org_a, 'parent').get(URL + 'stats/').status_code == 403
    assert make_client(org_a, 'school_staff').get(URL + 'stats/').status_code == 200
    from rest_framework.test import APIClient
    assert APIClient().get(URL + 'stats/').status_code in (401, 403)


@pytest.mark.django_db
def test_circular_acknowledge_and_list(org_a, org_b, make_client):
    admin, parent, other = make_client(org_a), make_client(org_a, 'parent'), make_client(org_b)
    c = _circular(org_a, admin)
    r = parent.post(f'{URL}circulars/{c.id}/acknowledge/', {'comments': 'ok'}, format='json')
    assert r.status_code == 201, r.content
    assert parent.post(f'{URL}circulars/{c.id}/acknowledge/', {}, format='json').status_code == 200
    assert CircularAcknowledgment.all_objects.count() == 1
    # listing: admin yes, parent no, other school 404
    r = admin.get(f'{URL}circulars/{c.id}/acknowledgments/')
    assert r.status_code == 200 and len(r.json()) == 1
    assert r.json()[0]['user'] == parent.user.id and r.json()[0]['comments'] == 'ok'
    assert parent.get(f'{URL}circulars/{c.id}/acknowledgments/').status_code == 403
    assert other.get(f'{URL}circulars/{c.id}/acknowledgments/').status_code == 404
    assert other.post(f'{URL}circulars/{c.id}/acknowledge/', {}, format='json').status_code == 404
    # unpublished circulars cannot be acknowledged (parents cannot even see them)
    d = _circular(org_a, admin, published=False)
    assert parent.post(f'{URL}circulars/{d.id}/acknowledge/', {}, format='json').status_code == 404
    assert admin.post(f'{URL}circulars/{d.id}/acknowledge/', {}, format='json').status_code == 400


@pytest.mark.django_db
def test_message_conversation_and_threads(org_a, org_b, make_client):
    u1, u2, out = make_client(org_a, 'school_staff'), make_client(org_a, 'parent'), make_client(org_b, 'parent')
    root = Message.all_objects.create(organization=org_a, sender=u1.user, recipient=u2.user,
                                      subject='Hello', content='hi')
    Message.all_objects.create(organization=org_a, sender=u2.user, recipient=u1.user,
                               subject='Re: Hello', content='yo', parent_message=root)
    reply = Message.all_objects.get(parent_message=root)
    for cl in (u1, u2):
        for mid in (root.id, reply.id):
            r = cl.get(f'{URL}messages/{mid}/conversation/')
            assert r.status_code == 200 and r.json()['id'] == str(root.id)
            assert len(r.json()['replies']) == 1
    assert out.get(f'{URL}messages/{root.id}/conversation/').status_code == 404
    t = u2.get(URL + 'messages/threads/').json()
    assert len(t) == 1 and t[0]['thread_id'] == str(root.id)
    assert t[0]['message_count'] == 2 and t[0]['unread_count'] == 1
    assert out.get(URL + 'messages/threads/').json() == []


@pytest.mark.django_db
def test_announcement_list_has_ui_fields_and_view_count(org_a, make_client):
    admin, parent = make_client(org_a), make_client(org_a, 'parent')
    from django.utils import timezone
    a = Announcement.all_objects.create(
        organization=org_a, title='t', content='body', is_published=True,
        publish_date=timezone.now(), created_by=admin.user)
    row = parent.get(URL + 'announcements/').json()
    row = (row['results'] if isinstance(row, dict) else row)[0]
    for k in ('content', 'announcement_type_display', 'target_audience_display', 'view_count'):
        assert k in row, k
    assert parent.get(f'{URL}announcements/{a.id}/').json()['view_count'] == 1
    assert admin.get(f'{URL}announcements/{a.id}/').json()['view_count'] == 1  # author view not counted
    assert admin.post(f'{URL}announcements/{a.id}/unpublish/').status_code == 200


@pytest.mark.django_db
def test_circular_ack_fields_and_unpublish(org_a, org_b, make_client):
    admin, parent = make_client(org_a), make_client(org_a, 'parent')
    make_client(org_a, 'parent'), make_client(org_b, 'parent')
    c = _circular(org_a, admin)
    c.requires_acknowledgment, c.target_audience, c.description = True, 'parents', 'sum'
    c.save()
    parent.post(f'{URL}circulars/{c.id}/acknowledge/', {}, format='json')
    for r in (admin.get(f'{URL}circulars/{c.id}/'), admin.get(URL + 'circulars/')):
        d = r.json()
        d = d if 'id' in d else d['results'][0]
        assert d['acknowledgment_count'] == 1
        assert d['total_recipients'] == 2  # only school A parents
        assert d['requires_acknowledgment'] is True and d['description'] == 'sum'
        assert 'issue_date' in d and 'expiry_date' in d
    assert parent.post(f'{URL}circulars/{c.id}/unpublish/').status_code == 403
    assert admin.post(f'{URL}circulars/{c.id}/unpublish/').json()['is_published'] is False


@pytest.mark.django_db
def test_message_list_includes_content(org_a, make_client):
    u1, u2 = make_client(org_a, 'school_staff'), make_client(org_a, 'parent')
    Message.all_objects.create(organization=org_a, sender=u1.user, recipient=u2.user, subject='s', content='hello')
    assert u2.get(URL + 'messages/inbox/').json()[0]['content'] == 'hello'


@pytest.mark.django_db
def test_my_circulars_by_role_and_tenant(org_a, org_b, make_client):
    admin, parent, student = make_client(org_a), make_client(org_a, 'parent'), make_client(org_a, 'student')
    other = make_client(org_b, 'parent')
    c_all = _circular(org_a, admin)
    c_par = _circular(org_a, admin)
    c_par.target_audience = 'parents'
    c_par.save()
    _circular(org_a, admin, published=False)
    ids = {r['id'] for r in parent.get(URL + 'circulars/my_circulars/').json()}
    assert ids == {str(c_all.id), str(c_par.id)}
    ids = {r['id'] for r in student.get(URL + 'circulars/my_circulars/').json()}
    assert ids == {str(c_all.id)}
    assert other.get(URL + 'circulars/my_circulars/').json() == []
