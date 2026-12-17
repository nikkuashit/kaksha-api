"""Platform-owner API for the message template map: /notifications/hub/templates/."""
import pytest

from notifications.hub import templatemap
from notifications.models import MessageTemplateMap
from tenants.models import AuditLog

pytestmark = pytest.mark.django_db
URL = '/notifications/hub/templates/'


@pytest.fixture
def owner(org_a, make_client):
    return make_client(org_a, 'super_admin', header_org=org_a)


@pytest.fixture
def rows(db):
    templatemap.sync_from_catalog()
    return MessageTemplateMap.objects


def bus(rows, channel='whatsapp', language='en'):
    return rows.get(event_type='bus_arriving', channel=channel, language=language)


def test_only_the_platform_owner_can_use_it(org_a, make_client, rows, anon_client):
    for role in ('school_admin', 'school_staff', 'parent', 'accountant', 'clerk'):
        c = make_client(org_a, role)
        assert c.get(URL).status_code == 403, role
        assert c.patch(f'{URL}{bus(rows).pk}/', {'approval_status': 'approved'}, format='json').status_code == 403
        assert c.post(URL + 'sync/').status_code == 403
    assert anon_client.get(URL).status_code in (401, 403)


def test_list_shows_exact_text_status_and_summary(owner, rows):
    r = owner.get(URL + '?channel=whatsapp&language=en&event_type=bus_arriving')
    assert r.status_code == 200
    body = r.json()
    assert body['count'] == 1 and body['summary']['total'] >= 30
    row = body['results'][0]
    assert row['body'] == 'Update from {{1}}: The school bus is arriving at {{2}} for {{3}}.'
    assert row['variables'] == ['school', 'stop', 'child'] and row['approval_status'] == 'draft'
    assert row['sendable'] is False and row['event_label'] == 'Bus arriving'


def test_filters_by_status_and_search(owner, rows):
    row = bus(rows)
    row.approval_status = 'submitted'
    row.save()
    assert owner.get(URL + '?status=submitted').json()['count'] == 1
    assert owner.get(URL + '?status=bogus').json()['count'] == MessageTemplateMap.objects.count()
    assert owner.get(URL + '?search=bus_arr').json()['count'] >= 1


def test_paste_id_and_approve_makes_it_sendable_and_audits(owner, rows):
    row = bus(rows)
    r = owner.patch(f'{URL}{row.pk}/', {'provider_template_id': ' HXabc123 ', 'approval_status': 'approved'},
                    format='json')
    assert r.status_code == 200
    out = r.json()
    assert out['provider_template_id'] == 'HXabc123' and out['sendable'] is True and out['approved_at']
    assert templatemap.resolve('bus_arriving', 'whatsapp', 'en')[0].pk == row.pk
    log = AuditLog.objects.filter(model_name='notifications.MessageTemplateMap').latest('created_at')
    assert log.changes['after']['approval_status'] == 'approved'


def test_cannot_approve_without_the_provider_id(owner, rows):
    wa = bus(rows)
    wa.provider_template_name = ''
    wa.save()
    r = owner.patch(f'{URL}{wa.pk}/', {'approval_status': 'approved'}, format='json')
    assert r.status_code == 400 and 'HX' in r.json()['approval_status'][0]
    sms = bus(rows, 'sms')
    r = owner.patch(f'{URL}{sms.pk}/', {'approval_status': 'approved'}, format='json')
    assert r.status_code == 400 and 'SMS template id' in r.json()['approval_status'][0]
    assert bus(rows).approval_status == 'draft'
    # voice needs no id
    voice = MessageTemplateMap.objects.filter(channel='voice').first()
    if voice is not None:
        assert owner.patch(f'{URL}{voice.pk}/', {'approval_status': 'approved'}, format='json').status_code == 200


def test_text_cannot_be_edited_and_values_are_validated(owner, rows):
    row = bus(rows)
    r = owner.patch(f'{URL}{row.pk}/', {'body': 'free text'}, format='json')
    assert r.status_code == 400 and 'body' in r.json()['detail']
    assert owner.patch(f'{URL}{row.pk}/', {'approval_status': 'live'}, format='json').status_code == 400
    assert owner.patch(f'{URL}{row.pk}/', {'provider_template_id': 'x' * 121}, format='json').status_code == 400
    assert owner.patch(f'{URL}{row.pk}/', {'dlt_template_id': 'x' * 61}, format='json').status_code == 400
    assert owner.patch(f'{URL}00000000-0000-0000-0000-000000000000/', {'notes': 'x'}, format='json').status_code == 404


def test_moving_back_to_draft_clears_approval_and_stops_sending(owner, rows):
    row = bus(rows)
    owner.patch(f'{URL}{row.pk}/', {'provider_template_id': 'HX1', 'approval_status': 'approved'}, format='json')
    r = owner.patch(f'{URL}{row.pk}/', {'approval_status': 'rejected', 'notes': 'Meta said no'}, format='json').json()
    assert r['approval_status'] == 'rejected' and r['approved_at'] is None and r['sendable'] is False
    assert templatemap.resolve('bus_arriving', 'whatsapp', 'en')[0] is None


def test_sync_creates_missing_rows_without_touching_existing(owner, rows):
    row = bus(rows)
    owner.patch(f'{URL}{row.pk}/', {'provider_template_id': 'HX1', 'approval_status': 'approved'}, format='json')
    MessageTemplateMap.objects.filter(event_type='fee_due_soon').delete()
    r = owner.post(URL + 'sync/')
    assert r.status_code == 200 and r.json()['created'] >= 1
    assert bus(rows).approval_status == 'approved' and bus(rows).provider_template_id == 'HX1'
