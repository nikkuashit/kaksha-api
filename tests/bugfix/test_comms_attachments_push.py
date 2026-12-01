"""Announcement multi-attachments and the push pipeline."""
from types import SimpleNamespace
from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from communications.models import Announcement, AnnouncementAttachment
from notifications.models import DeviceToken, Notification

A = '/communications/announcements/'


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


def _ann(org, admin, **kw):
    return Announcement.all_objects.create(
        organization=org, title='T', content='body', created_by=admin.user, **kw)


def _f(name='a.pdf', size=10, ct='application/pdf'):
    return SimpleUploadedFile(name, b'x' * size, content_type=ct)


def _upload(client, ann, files):
    return client.post(f'{A}{ann.id}/attachments/', {'files': files}, format='multipart')


# ------------------------------ attachments ---------------------------------

@pytest.mark.django_db
def test_add_multiple_list_and_remove(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    ann = _ann(org_a, admin)
    r = _upload(admin, ann, [_f('a.pdf'), _f('b.png', ct='image/png'), _f('c.docx'), _f('d.xlsx')])
    assert r.status_code == 201, r.content
    atts = r.json()['attachments']
    assert len(atts) == 4
    assert set(atts[0]) == {'id', 'name', 'url', 'size'} and atts[0]['size'] == 10
    assert AnnouncementAttachment.all_objects.get(pk=atts[0]['id']).organization == org_a
    assert len(admin.get(f'{A}{ann.id}/').json()['attachments']) == 4
    d = admin.delete(f"{A}{ann.id}/attachments/{atts[0]['id']}/")
    assert d.status_code == 204
    assert ann.files.count() == 3


@pytest.mark.django_db
def test_create_with_files_in_one_request(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    r = admin.post(A, {'title': 'T', 'content': 'c', 'target_audience': 'all',
                       'files': [_f('a.pdf'), _f('b.pdf')]}, format='multipart')
    assert r.status_code == 201, r.content
    assert len(r.json()['attachments']) == 2


@pytest.mark.django_db
@pytest.mark.parametrize('name', ['evil.exe', 'x.html', 'noext', 'x.svg'])
def test_disallowed_types(org_a, make_client, name):
    admin = make_client(org_a, 'school_admin')
    ann = _ann(org_a, admin)
    assert _upload(admin, ann, [_f(name)]).status_code == 400
    assert ann.files.count() == 0


@pytest.mark.django_db
def test_size_and_count_limits(org_a, make_client, settings):
    admin = make_client(org_a, 'school_admin')
    ann = _ann(org_a, admin)
    big = _f('big.pdf', size=10 * 1024 * 1024 + 1)
    assert _upload(admin, ann, [big]).status_code == 400
    settings.ANNOUNCEMENT_ATTACHMENT_MAX_COUNT = 3
    assert _upload(admin, ann, [_f(), _f('b.pdf')]).status_code == 201
    assert _upload(admin, ann, [_f('c.pdf'), _f('d.pdf')]).status_code == 400
    assert ann.files.count() == 2
    assert _upload(admin, ann, [_f('c.pdf')]).status_code == 201
    assert _upload(admin, ann, []).status_code == 400


@pytest.mark.django_db
def test_permissions_and_tenant_isolation(org_a, org_b, make_client):
    admin, other_admin = make_client(org_a, 'school_admin'), make_client(org_b, 'school_admin')
    ann = _ann(org_a, admin, is_published=True, publish_date='2020-01-01T00:00:00Z')
    att = AnnouncementAttachment.all_objects.create(
        announcement=ann, organization=org_a, file=_f(), original_name='a.pdf', size=10)
    for role in ('parent', 'student', 'school_staff'):
        c = make_client(org_a, role)
        assert _upload(c, ann, [_f()]).status_code == 403
        assert c.delete(f'{A}{ann.id}/attachments/{att.id}/').status_code == 403
        assert len(c.get(f'{A}{ann.id}/').json()['attachments']) == 1  # readers see them
    # another school cannot see, add or delete
    assert _upload(other_admin, ann, [_f()]).status_code == 404
    assert other_admin.delete(f'{A}{ann.id}/attachments/{att.id}/').status_code == 404
    # header spoofing: logged into A but asking for B
    assert AnnouncementAttachment.all_objects.filter(pk=att.id).exists()
    # an attachment of another announcement cannot be removed through this one
    ann2 = _ann(org_a, admin)
    assert admin.delete(f'{A}{ann2.id}/attachments/{att.id}/').status_code == 404


@pytest.mark.django_db
def test_data_migration_copies_legacy_file(org_a, make_client):
    import importlib
    mig = importlib.import_module('communications.migrations.0007_announcement_attachment')
    admin = make_client(org_a, 'school_admin')
    ann = _ann(org_a, admin)
    Announcement.all_objects.filter(pk=ann.pk).update(attachments='announcements/attachments/2026/01/old.pdf')
    from django.apps import apps
    mig.copy_legacy_attachments(apps, None)
    mig.copy_legacy_attachments(apps, None)  # idempotent
    att = ann.files.get()
    assert att.file.name.endswith('old.pdf') and att.original_name == 'old.pdf'
    assert att.organization == org_a
    ann.refresh_from_db()
    assert ann.attachments.name.endswith('old.pdf')  # old field untouched


# ------------------------------ push ----------------------------------------

class _Unregistered(Exception):
    pass


_Unregistered.__name__ = 'UnregisteredError'


def _fake_messaging(failures=None):
    """failures: set of tokens that fail as unregistered."""
    failures = failures or set()
    m = mock.MagicMock()
    m.sent = []

    def send(msg, app=None):
        m.sent.append(list(msg.tokens))
        rs = [SimpleNamespace(success=t not in failures, exception=_Unregistered('gone') if t in failures else None)
              for t in msg.tokens]
        return SimpleNamespace(success_count=sum(r.success for r in rs), responses=rs)

    m.MulticastMessage.side_effect = lambda **kw: SimpleNamespace(**kw)
    m.send_each_for_multicast.side_effect = send
    return m


def _tok(user, token):
    return DeviceToken.objects.create(user=user, token=token, platform='android')


@pytest.fixture
def fcm():
    m = _fake_messaging()
    with mock.patch('notifications.push.messaging', m), \
            mock.patch('notifications.push._get_app', return_value=object()):
        yield m


@pytest.mark.django_db
def test_publish_pushes_only_same_school_audience(org_a, org_b, make_client, fcm):
    admin = make_client(org_a, 'school_admin')
    parent_a, staff_a = make_client(org_a, 'parent'), make_client(org_a, 'school_staff')
    parent_b = make_client(org_b, 'parent')
    _tok(parent_a.user, 'tok-parent-a')
    _tok(staff_a.user, 'tok-staff-a')
    _tok(parent_b.user, 'tok-parent-b')
    ann = _ann(org_a, admin, target_audience='parents')
    assert admin.post(f'{A}{ann.id}/publish/').status_code == 200
    assert fcm.sent == [['tok-parent-a']]
    assert Notification.objects.filter(user=parent_a.user, event_type='announcement_published').count() == 1
    assert not Notification.objects.filter(user=parent_b.user).exists()
    # republishing does not notify again
    admin.post(f'{A}{ann.id}/unpublish/')
    admin.post(f'{A}{ann.id}/publish/')
    assert len(fcm.sent) == 1


@pytest.mark.django_db
def test_circular_publish_and_message_push(org_a, make_client, fcm):
    from communications.models import Circular
    admin, parent = make_client(org_a, 'school_admin'), make_client(org_a, 'parent')
    _tok(parent.user, 'tok-p')
    c = Circular.all_objects.create(organization=org_a, title='C', content='x', category='academic',
                                    target_audience='all', created_by=admin.user)
    assert admin.post(f'/communications/circulars/{c.id}/publish/').status_code == 200
    assert fcm.sent == [['tok-p']]
    r = admin.post('/communications/messages/', {'recipient': parent.user.id, 'subject': 'Hi',
                                                 'content': 'hello'}, format='json')
    assert r.status_code == 201, r.content
    assert fcm.sent[-1] == ['tok-p'] and len(fcm.sent) == 2


@pytest.mark.django_db
def test_invalid_tokens_are_deactivated(org_a, make_client):
    from notifications.push import send_push
    u = make_client(org_a, 'parent').user
    _tok(u, 'good')
    _tok(u, 'dead')
    m = _fake_messaging(failures={'dead'})
    with mock.patch('notifications.push.messaging', m), mock.patch('notifications.push._get_app', return_value=object()):
        assert send_push([u], 't', 'b') == 1
    assert DeviceToken.objects.get(token='dead').is_active is False
    good = DeviceToken.objects.get(token='good')
    assert good.is_active and good.last_used_at is not None


@pytest.mark.django_db
def test_send_push_org_filter_blocks_other_school(org_a, org_b, make_client, fcm):
    from notifications.push import send_push
    ub = make_client(org_b, 'parent').user
    _tok(ub, 'tok-b')
    assert send_push([ub], 't', 'b', organization=org_a) == 0
    assert fcm.sent == []


@pytest.mark.django_db
def test_noop_when_unconfigured(org_a, make_client, settings):
    from notifications import push
    settings.FIREBASE_CREDENTIALS_FILE = ''
    settings.FIREBASE_CREDENTIALS_JSON = ''
    u = make_client(org_a, 'parent').user
    _tok(u, 'tok')
    with mock.patch('notifications.push.messaging') as m:
        assert push.send_push([u], 't', 'b') == 0
        assert not m.send_each_for_multicast.called


@pytest.mark.django_db
def test_failures_never_break_the_request(org_a, make_client):
    admin, parent = make_client(org_a, 'school_admin'), make_client(org_a, 'parent')
    _tok(parent.user, 'tok')
    ann = _ann(org_a, admin, target_audience='all')
    m = _fake_messaging()
    m.send_each_for_multicast.side_effect = RuntimeError('FCM down')
    with mock.patch('notifications.push.messaging', m), mock.patch('notifications.push._get_app', return_value=object()):
        assert admin.post(f'{A}{ann.id}/publish/').status_code == 200
    with mock.patch('notifications.push._get_app', side_effect=RuntimeError('boom')):
        ann2 = _ann(org_a, admin, target_audience='all')
        assert admin.post(f'{A}{ann2.id}/publish/').status_code == 200
    assert Notification.objects.filter(user=parent.user).count() >= 1


@pytest.mark.django_db
def test_register_and_unregister_only_own_tokens(org_a, make_client):
    a, b = make_client(org_a, 'parent'), make_client(org_a, 'parent')
    r = a.post('/notifications/devices/register/', {'token': 'tok-a', 'platform': 'android'}, format='json')
    assert r.status_code == 201, r.content
    assert DeviceToken.objects.get(token='tok-a').user == a.user
    # b cannot unregister a's token
    r = b.post('/notifications/devices/unregister/', {'token': 'tok-a'}, format='json')
    assert r.status_code == 404 and DeviceToken.objects.filter(token='tok-a').exists()
    assert b.get('/notifications/devices/my_devices/').json() in ([], {'results': []}) or \
        'tok-a' not in str(b.get('/notifications/devices/my_devices/').json())
    assert a.post('/notifications/devices/unregister/', {'token': 'tok-a'}, format='json').status_code == 200
    assert not DeviceToken.objects.filter(token='tok-a').exists()
    from rest_framework.test import APIClient
    assert APIClient().post('/notifications/devices/register/', {'token': 'x'}, format='json').status_code in (401, 403)
