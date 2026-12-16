"""Caps, usage ledger, audit hygiene."""
import json
from decimal import Decimal

import pytest

from notifications.hub import clock, engine, publish
from notifications.hub.adapters import MockProvider
from notifications.models import HubSettings, Notification, NotificationDelivery, UsageLedger, record_usage
from tenants.models import AuditLog
from tests.notifications_hub.conftest import deliveries, ist, sent, tick

pytestmark = pytest.mark.django_db


def test_daily_cap_holds_low_severity_until_tomorrow_and_alerts_admins(world):
    HubSettings.all_objects.filter(organization=world.org).update(daily_cap_per_channel={'whatsapp': 1})
    a = world.guardian(phone='9600000001')
    b = world.guardian(phone='9600000002', student=world.student, primary=False)
    ev = publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()
    assert len(sent('whatsapp')) == 1
    held = deliveries(ev, 'whatsapp', status='held').get()
    assert held.error_code == 'cap_daily'
    assert Notification.objects.filter(user=world.principal.user, event_type='notification_usage').exists()
    tick(at=ist(17, 7, 30))
    assert len(sent('whatsapp')) == 2 and deliveries(ev, 'whatsapp', status='held').count() == 0


def test_sev5_is_never_dropped_by_a_cap(world):
    HubSettings.all_objects.filter(organization=world.org).update(
        daily_cap_per_channel={'whatsapp': 1, 'sms': 1, 'voice': 1}, monthly_cost_cap=Decimal('0.01'))
    world.guardian(emergency=True, phone='9600000011')
    world.guardian(emergency=True, phone='9600000012', primary=False, priority=2)
    publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()                                                      # uses the cap up
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    assert {d.status for d in deliveries(ev, 'whatsapp')} == {'sent'}
    assert {d.status for d in deliveries(ev, 'voice')} == {'sent'}
    assert len(sent('voice')) == 2


def test_monthly_cost_cap_holds_paid_channels_until_next_month(world):
    HubSettings.all_objects.filter(organization=world.org).update(monthly_cost_cap=Decimal('0.30'))
    world.guardian()
    first = publish('bus_arriving', student=world.student, payload={'stop': 'A'}, organization=world.org,
                    subject_key='a')
    tick()
    assert len(sent('whatsapp')) == 1                           # 0.35 estimated: now over the 0.30 cap
    clock.advance(3 * 3600)
    second = publish('bus_arriving', student=world.student, payload={'stop': 'B'}, organization=world.org,
                     subject_key='b')
    tick()
    d = deliveries(second, 'whatsapp').get()
    assert d.status == 'held' and d.error_code == 'cap_monthly'
    from datetime import datetime
    from tests.notifications_hub.conftest import IST
    assert d.scheduled_for == datetime(2027, 1, 1, tzinfo=IST)


def test_threshold_alert_before_the_cap(world):
    HubSettings.all_objects.filter(organization=world.org).update(
        daily_cap_per_channel={'whatsapp': 5}, alert_threshold_percent=40)
    for i in range(2):
        world.guardian(phone=f'96000001{i}0', primary=bool(i == 0), student=world.student)
    publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()
    assert Notification.objects.filter(user=world.principal.user, event_type='notification_usage',
                                       title='Notification limit almost reached').exists()


# ------------------------------------------------------------ usage ledger

def test_usage_ledger_counts_each_send_by_channel_and_event(world):
    world.guardian()
    publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()
    rows = {(r.channel, r.event_type): r for r in UsageLedger.all_objects.filter(organization=world.org)}
    assert rows[('whatsapp', 'bus_arriving')].count == 1
    assert rows[('whatsapp', 'bus_arriving')].est_cost == Decimal('0.35')
    assert rows[('whatsapp', 'bus_arriving')].period == '2026-12'
    assert 'sms' not in {c for c, _ in rows}


def test_record_usage_increments_accumulate_and_are_per_key(org_a, org_b):
    for _ in range(25):
        record_usage(org_a, 'sms', 'fee_overdue', Decimal('0.2'))
    record_usage(org_a, 'sms', None, Decimal('1'), count=3)
    record_usage(org_b, 'sms', 'fee_overdue', Decimal('0.2'))
    a = UsageLedger.all_objects.get(organization=org_a, channel='sms', event_type='fee_overdue')
    assert a.count == 25 and a.est_cost == Decimal('5.0')
    assert UsageLedger.all_objects.get(organization=org_a, channel='sms', event_type='').count == 3
    assert UsageLedger.all_objects.get(organization=org_b, channel='sms').count == 1
    assert UsageLedger.all_objects.filter(organization=org_a, channel='sms').count() == 2


def test_record_usage_survives_a_lost_creation_race(org_a, monkeypatch):
    """Another worker created the row after our UPDATE matched nothing: our INSERT hits the unique
    constraint and we fall back to a second UPDATE (no lost increment, no crash)."""
    from django.db.models.query import QuerySet
    record_usage(org_a, 'voice', 'fee_overdue', Decimal('1.00'))         # the "other worker's" row
    real_update, calls = QuerySet.update, {'n': 0}

    def first_update_misses(self, **kw):
        if self.model is UsageLedger and calls['n'] == 0:
            calls['n'] = 1
            return 0
        return real_update(self, **kw)

    monkeypatch.setattr(QuerySet, 'update', first_update_misses)
    record_usage(org_a, 'voice', 'fee_overdue', Decimal('1.00'))
    row = UsageLedger.all_objects.get(organization=org_a, channel='voice')
    assert row.count == 2 and row.est_cost == Decimal('2.00')


def test_record_usage_contract_fields():
    names = {f.name for f in UsageLedger._meta.get_fields()}
    assert {'organization', 'period', 'channel', 'count', 'est_cost'} <= names


def test_test_send_counts_toward_usage_not_toward_caps(world):
    HubSettings.all_objects.filter(organization=world.org).update(daily_cap_per_channel={'whatsapp': 1})
    world.principal.profile.phone = '9700000000'
    world.principal.profile.save()
    out = engine.send_test_message(world.org, world.principal.user, 'whatsapp')
    assert out['ok'] and out['masked_to'].endswith('0000') and '9700000000' not in json.dumps(out)
    assert UsageLedger.all_objects.get(organization=world.org, channel='whatsapp').count == 1
    world.guardian()
    publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()
    assert len([s for s in sent('whatsapp') if s['template_key'] != 'kaksha_test_send']) == 1   # cap not used up by the test


# ------------------------------------------------------------ audit hygiene

def test_audit_rows_exist_for_state_changes_and_carry_no_pii_or_text(world):
    g = world.guardian(emergency=True, phone='9812345678')
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    tick(601)
    engine.acknowledge_event(ev, 'staff')
    rows = list(AuditLog.objects.filter(organization=world.org, action__startswith='notify_'))
    actions = {r.action for r in rows}
    assert {'notify_event', 'notify_sent', 'notify_acknowledged'} <= actions
    blob = json.dumps([[r.changes, r.object_repr, r.model_name] for r in rows], ensure_ascii=False)
    for secret in ('9812345678', g.email, 'Aarav', 'was marked absent', 'Dear parent', g.last_name):
        assert secret not in blob, secret


def test_masked_contact_only_on_deliveries(world):
    world.guardian(phone='9812345678')
    ev = publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    d = deliveries(ev, 'whatsapp').get()
    assert d.contact_masked == '******5678'
    tick()
    d.refresh_from_db()
    assert '9812345678' not in json.dumps({f.name: str(getattr(d, f.name)) for f in d._meta.fields})
