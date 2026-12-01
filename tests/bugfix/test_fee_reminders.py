"""Fee reminders: stages, idempotency, exclusions, late fee, isolation, roles, push, command."""
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

import pytest
from django.core.management import call_command

from communications.models import EmailLog, SMSLog
from fees import reminders
from fees.models import FeeReminderLog, FeeReminderSettings
from notifications.models import Notification
from tests.bugfix.money_helpers import link_parent, make_fee

pytestmark = pytest.mark.django_db

TODAY = date(2026, 6, 15)
BASE = '/fees/fee-reminders/'


def enable(org, **kw):
    return FeeReminderSettings.all_objects.update_or_create(
        organization=org, defaults=dict(enabled=True, **kw))[0]


def fee_with_parent(org, make_client, due_in=3, amount='1000.00', status='pending'):
    fee = make_fee(org, amount=amount)
    fee.due_date = TODAY + timedelta(days=due_in)
    fee.status = status
    fee.save()
    parent = make_client(org, 'parent')
    link_parent(org, parent.profile, fee.student)
    return fee, parent


def run(org, **kw):
    return reminders.run_reminders(org, today=TODAY, **kw)


# ------------------------------- stages -----------------------------------

class Cfg:
    days_before_due = [3, 0]
    overdue_every_days = 7
    max_overdue_reminders = 4


@pytest.mark.parametrize('delta,expected', [
    (10, None), (4, None), (3, 'before_3'), (2, 'before_3'), (1, 'before_3'),
    (0, 'due_today'), (-1, None), (-6, None), (-7, 'overdue_7'), (-13, 'overdue_7'),
    (-14, 'overdue_14'), (-28, 'overdue_28'), (-90, 'overdue_28'),
])
def test_stage_selection(delta, expected):
    assert reminders.stage_for(TODAY + timedelta(days=delta), TODAY, Cfg) == expected


def test_stage_skips_already_delivered():
    assert reminders.stage_for(TODAY + timedelta(days=2), TODAY, Cfg, {'before_3'}) is None


def test_max_overdue_zero_means_none():
    class C(Cfg):
        max_overdue_reminders = 0
    assert reminders.stage_for(TODAY - timedelta(days=30), TODAY, C) is None


# ------------------------ defaults, idempotency, exclusions --------------------

def test_disabled_by_default_sends_nothing(org_a, make_client):
    fee_with_parent(org_a, make_client, due_in=3)
    r = run(org_a)
    assert r['enabled'] is False and r['sent'] == 0
    assert Notification.objects.count() == 0 and FeeReminderLog.all_objects.count() == 0


def test_sends_once_then_nothing(org_a, make_client):
    enable(org_a)
    fee, parent = fee_with_parent(org_a, make_client, due_in=3)
    r = run(org_a)
    assert (r['sent'], r['failed'], r['qualifying']) == (1, 0, 1)
    n = Notification.objects.get(user=parent.user)
    assert n.event_type == 'fee_reminder'
    assert 'Rs 1,000.00' in n.body and fee.fee_structure.fee_type.name in n.body and fee.student.full_name in n.body
    log = FeeReminderLog.all_objects.get()
    assert (log.stage, log.channel, log.success, log.organization) == ('before_3', 'in_app', True, org_a)
    again = run(org_a)
    assert again['sent'] == 0 and again['skipped'] == 1
    assert Notification.objects.count() == 1


def test_next_stage_after_first(org_a, make_client):
    enable(org_a)
    fee, _ = fee_with_parent(org_a, make_client, due_in=3)
    run(org_a)
    assert reminders.run_reminders(org_a, today=TODAY + timedelta(days=3))['sent'] == 1
    assert sorted(FeeReminderLog.all_objects.values_list('stage', flat=True)) == ['before_3', 'due_today']


def test_excluded_fees(org_a, make_client):
    enable(org_a)
    partial, _ = fee_with_parent(org_a, make_client, status='partial')
    partial.paid_amount = Decimal('400.00')
    partial.save()
    paid, _ = fee_with_parent(org_a, make_client, status='paid')
    waived, _ = fee_with_parent(org_a, make_client, status='waived')
    cancelled, _ = fee_with_parent(org_a, make_client, status='cancelled')
    settled, _ = fee_with_parent(org_a, make_client, status='partial')
    settled.paid_amount = settled.final_amount
    settled.save()
    r = run(org_a)
    assert r['sent'] == 1
    assert FeeReminderLog.all_objects.get().student_fee_id == partial.id
    assert 'Rs 600.00' in Notification.objects.get().body


def test_late_fee_included(org_a, make_client):
    enable(org_a)
    fee, _ = fee_with_parent(org_a, make_client, due_in=-7)
    fs = fee.fee_structure
    fs.late_fee_type, fs.late_fee_per_day, fs.grace_days = 'daily_fixed', Decimal('10'), 0
    fs.save()
    assert run(org_a)['sent'] == 1
    body = Notification.objects.get().body
    assert 'Rs 1,070.00' in body and 'late fee Rs 70.00' in body and 'overdue' in body
    assert FeeReminderLog.all_objects.get().stage == 'overdue_7'


def test_no_linked_parent_is_skipped_not_logged(org_a):
    enable(org_a)
    fee = make_fee(org_a)
    fee.due_date = TODAY + timedelta(days=3)
    fee.save()
    r = run(org_a)
    assert r['sent'] == 0 and r['skipped'] == 1
    assert FeeReminderLog.all_objects.count() == 0


def test_dry_run_counts_without_sending(org_a, make_client):
    enable(org_a)
    fee_with_parent(org_a, make_client, due_in=0)
    r = run(org_a, dry_run=True)
    assert r['qualifying'] == 1 and r['sent'] == 0 and r['dry_run'] is True
    assert Notification.objects.count() == 0 and FeeReminderLog.all_objects.count() == 0


def test_sms_and_email_recorded_only_when_enabled(org_a, make_client):
    enable(org_a, send_sms=True, send_email=True)
    fee_with_parent(org_a, make_client)
    run(org_a)
    assert SMSLog.all_objects.filter(organization=org_a).count() == 1
    assert EmailLog.all_objects.filter(organization=org_a).count() == 1
    assert set(FeeReminderLog.all_objects.values_list('channel', flat=True)) == {'in_app', 'sms', 'email'}
    run(org_a)
    assert SMSLog.all_objects.count() == 1


def test_no_sms_when_flag_off(org_a, make_client):
    enable(org_a)
    fee_with_parent(org_a, make_client)
    run(org_a)
    assert SMSLog.all_objects.count() == 0 and EmailLog.all_objects.count() == 0


# --------------------------- isolation and failures ----------------------------

def test_schools_do_not_cross(org_a, org_b, make_client):
    enable(org_a)
    fa, pa = fee_with_parent(org_a, make_client)
    fb, pb = fee_with_parent(org_b, make_client)   # school B has no settings: off
    assert run(org_a)['sent'] == 1
    assert Notification.objects.filter(user=pb.user).count() == 0
    assert FeeReminderLog.all_objects.filter(organization=org_b).count() == 0
    enable(org_b)
    assert run(org_a)['sent'] == 0                  # A's run never touches B's fees
    assert run(org_b)['sent'] == 1
    assert Notification.objects.filter(user=pa.user).count() == 1


def test_one_failure_does_not_stop_others(org_a, make_client):
    enable(org_a)
    f1, p1 = fee_with_parent(org_a, make_client)
    f2, p2 = fee_with_parent(org_a, make_client)
    real = reminders.notify_and_push
    calls = []

    def flaky(user_ids, *a, **kw):
        calls.append(user_ids)
        if len(calls) == 1:
            raise RuntimeError('boom')
        return real(user_ids, *a, **kw)

    with mock.patch('fees.reminders.notify_and_push', side_effect=flaky):
        r = run(org_a)
    assert (r['sent'], r['failed']) == (1, 1)
    failed = FeeReminderLog.all_objects.get(success=False)
    assert 'boom' in failed.error
    # next run retries the failed one only
    r2 = run(org_a)
    assert r2['sent'] == 1 and FeeReminderLog.all_objects.filter(success=True).count() == 2


def test_push_is_called_with_fee_payload(org_a, make_client):
    enable(org_a)
    fee, parent = fee_with_parent(org_a, make_client)
    m = mock.MagicMock()
    m.send_each_for_multicast.return_value = mock.MagicMock(responses=[])
    from notifications.models import DeviceToken
    DeviceToken.objects.create(user=parent.user, token='tok-1')
    with mock.patch('notifications.push.messaging', m), \
            mock.patch('notifications.push._get_app', return_value=object()):
        assert run(org_a)['sent'] == 1
    assert m.MulticastMessage.call_args.kwargs['data']['event_type'] == 'fee_reminder'
    assert m.MulticastMessage.call_args.kwargs['data']['student_fee_id'] == str(fee.pk)


# --------------------------------- API ----------------------------------------

def test_roles_and_anon(org_a, make_client, anon_client):
    for role in ('parent', 'student', 'school_staff'):
        c = make_client(org_a, role)
        assert c.get(f'{BASE}settings/').status_code == 403
        assert c.patch(f'{BASE}settings/', {'enabled': True}, format='json').status_code == 403
        assert c.post(f'{BASE}send_now/', {}, format='json').status_code == 403
        assert c.get(f'{BASE}log/').status_code == 403
    assert anon_client.get(f'{BASE}settings/').status_code in (401, 403)
    assert not FeeReminderSettings.all_objects.exists()


def test_settings_defaults_and_patch(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    d = admin.get(f'{BASE}settings/').json()
    assert d == {'enabled': False, 'days_before_due': [3, 0], 'overdue_every_days': 7,
                 'max_overdue_reminders': 4, 'send_sms': False, 'send_email': False}
    r = admin.patch(f'{BASE}settings/', {'enabled': True, 'days_before_due': [0, 5, 5], 'send_sms': True},
                    format='json')
    assert r.status_code == 200 and r.json()['days_before_due'] == [5, 0] and r.json()['enabled'] is True
    assert admin.get(f'{BASE}settings/').json()['send_sms'] is True
    assert FeeReminderSettings.all_objects.filter(organization=org_a).count() == 1
    for bad in ({'overdue_every_days': 0}, {'days_before_due': [-1]}, {'max_overdue_reminders': 99}):
        assert admin.patch(f'{BASE}settings/', bad, format='json').status_code == 400


def test_settings_isolated_between_schools(org_a, org_b, make_client):
    a, b = make_client(org_a, 'school_admin'), make_client(org_b, 'school_admin')
    a.patch(f'{BASE}settings/', {'enabled': True}, format='json')
    assert b.get(f'{BASE}settings/').json()['enabled'] is False
    assert a.get(f'{BASE}settings/', HTTP_X_ORG_SLUG=org_b.slug).status_code in (200, 403)
    cross = make_client(org_a, 'school_admin', header_org=org_b)
    assert cross.get(f'{BASE}settings/').status_code in (403, 404)


def test_send_now_preview_send_and_log(org_a, org_b, make_client):
    admin = make_client(org_a, 'school_admin')
    fee, parent = fee_with_parent(org_a, make_client, due_in=0)
    fee.due_date = date.today()
    fee.save()
    other = make_client(org_b, 'school_admin')
    # disabled: preview works (0 because disabled), real send is refused
    assert admin.post(f'{BASE}send_now/', {'dry_run': True}, format='json').json()['enabled'] is False
    assert admin.post(f'{BASE}send_now/', {}, format='json').status_code == 400
    admin.patch(f'{BASE}settings/', {'enabled': True}, format='json')
    p = admin.post(f'{BASE}send_now/', {'dry_run': True}, format='json').json()
    assert p['qualifying'] == 1 and p['sent'] == 0
    r = admin.post(f'{BASE}send_now/', {}, format='json').json()
    assert (r['sent'], r['skipped'], r['failed']) == (1, 0, 0)
    assert admin.post(f'{BASE}send_now/', {}, format='json').json()['sent'] == 0
    log = admin.get(f'{BASE}log/').json()
    assert log['count'] == 1 and log['results'][0]['stage'] == 'due_today'
    assert log['results'][0]['fee_name'] == 'Tuition' and log['results'][0]['success'] is True
    assert other.get(f'{BASE}log/').json()['count'] == 0


def test_send_now_with_specific_fee_ids(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    f1, _ = fee_with_parent(org_a, make_client, due_in=0)
    f2, _ = fee_with_parent(org_a, make_client, due_in=0)
    for f in (f1, f2):
        f.due_date = date.today()
        f.save()
    admin.patch(f'{BASE}settings/', {'enabled': True}, format='json')
    r = admin.post(f'{BASE}send_now/', {'student_fees': [str(f1.pk)]}, format='json').json()
    assert r['sent'] == 1
    assert FeeReminderLog.all_objects.get().student_fee_id == f1.id


# -------------------------------- command ---------------------------------------

def test_command_dry_run_and_real(org_a, org_b, make_client):
    enable(org_a)
    fee, _ = fee_with_parent(org_a, make_client, due_in=0)
    fee.due_date = date.today()
    fee.save()
    fee_with_parent(org_b, make_client, due_in=0)   # B disabled
    out = StringIO()
    call_command('send_fee_reminders', '--dry-run', stdout=out)
    assert 'school-a: would send 1' in out.getvalue() and 'school-b: reminders disabled' in out.getvalue()
    assert Notification.objects.count() == 0
    out = StringIO()
    call_command('send_fee_reminders', '--org', 'school-a', stdout=out)
    assert 'school-a: sent 1' in out.getvalue() and 'school-b' not in out.getvalue()
    assert Notification.objects.count() == 1
    call_command('send_fee_reminders', stdout=StringIO())
    assert Notification.objects.count() == 1
