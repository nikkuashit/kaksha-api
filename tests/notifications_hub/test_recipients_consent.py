"""Who is contacted: cut-off, portal access, priority, custody, consent/STOP, language, soft delete, tenants."""
from datetime import timedelta

import pytest
from django.utils import timezone

from academics.models import Parent, StudentParent
from notifications.hub import clock, engine, publish
from notifications.hub import recipients as rec
from notifications.hub.adapters.base import StatusUpdate
from notifications.models import ChannelConsent, HubSettings, NotificationDelivery
from tests.notifications_hub.conftest import deliveries, enable_hub, sent, tick

pytestmark = pytest.mark.django_db
FEE = {'amount': '1000.00', 'due_date': '2026-12-20'}


def test_ended_and_future_ended_links(world):
    yesterday = timezone.localdate() - timedelta(days=1)
    tomorrow = timezone.localdate() + timedelta(days=1)
    gone = world.guardian(end_date=yesterday, phone='9000000001')
    today_end = world.guardian(end_date=timezone.localdate(), phone='9000000002')   # ends today: already ended
    still = world.guardian(end_date=tomorrow, phone='9000000003')
    got = {r.guardian.pk for r in rec.resolve_guardians(world.student, 2)}
    assert got == {still.pk}
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    assert {s['to'] for s in sent()} == {'9000000003'}
    assert not deliveries(ev, guardian=gone).exists()


def test_ended_link_between_publish_and_send_is_never_contacted(world):
    g = world.guardian()
    ev = publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    StudentParent.objects.filter(parent=g).update(end_date=timezone.localdate() - timedelta(days=1))
    tick()
    assert not sent()
    d = deliveries(ev, 'whatsapp').get()
    assert d.status == 'skipped' and d.error_code == 'recipient_ended'


def test_deleted_or_inactive_guardian_record_is_excluded(world):
    a = world.guardian(phone='9000000011')
    b = world.guardian(phone='9000000012')
    c = world.guardian(phone='9000000013')
    Parent.all_objects.filter(pk=a.pk).update(deleted_at=timezone.now())
    Parent.all_objects.filter(pk=b.pk).update(is_active=False)
    assert {r.guardian.pk for r in rec.resolve_guardians(world.student, 2)} == {c.pk}


def test_soft_deleted_student_gets_nothing(world):
    world.guardian()
    world.student.soft_delete()
    assert rec.resolve_guardians(world.student, 5) == []
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    assert not sent() and not NotificationDelivery.all_objects.exists()


def test_student_deleted_after_publish_is_skipped_at_send_time(world):
    world.guardian(emergency=True)
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    world.student.soft_delete()
    tick()
    assert not sent()


def test_portal_access_controls_inapp_but_not_phone(world):
    portal_off = world.guardian(primary=True, portal=False)
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    assert not deliveries(ev, 'in_app').exists() and not deliveries(ev, 'push').exists()
    assert deliveries(ev, 'whatsapp').filter(guardian=portal_off).exists()


def test_non_primary_without_portal_is_not_contacted_for_low_severity_but_is_for_sev5_if_emergency(world):
    world.guardian(primary=True, phone='9000000021')
    far = world.guardian(primary=False, portal=False, emergency=True, phone='9000000022')
    assert far.pk not in {r.guardian.pk for r in rec.resolve_guardians(world.student, 2)}
    assert {r.guardian.pk for r in rec.resolve_guardians(world.student, 5)} == {far.pk}   # emergency contacts only


def test_sev5_contacts_all_emergency_contacts_in_priority_order_sev2_primary_and_portal(world):
    third = world.guardian(primary=False, emergency=True, priority=3, phone='9000000033')
    first = world.guardian(primary=True, emergency=True, priority=1, phone='9000000031')
    second = world.guardian(primary=False, emergency=True, priority=2, phone='9000000032', portal=False)
    plain = world.guardian(primary=False, emergency=False, priority=0, phone='9000000034', portal=True)
    order5 = [r.guardian.pk for r in rec.resolve_guardians(world.student, 5)]
    assert order5 == [first.pk, second.pk, third.pk]
    assert {r.guardian.pk for r in rec.resolve_guardians(world.student, 2)} == {first.pk, plain.pk, third.pk}


def test_sev5_with_no_emergency_flag_falls_back_to_all_linked_guardians(world):
    a = world.guardian(primary=True, phone='9000000041')
    b = world.guardian(primary=False, phone='9000000042')
    assert {r.guardian.pk for r in rec.resolve_guardians(world.student, 5)} == {a.pk, b.pk}


def test_two_guardians_sharing_a_phone_get_one_message(world):
    world.guardian(phone='9111111111', priority=1)
    world.guardian(phone='+91 91111-11111', primary=False, priority=2)
    ev = publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    assert deliveries(ev, 'whatsapp').count() == 1


def test_guardian_of_another_school_is_never_contacted(world, world_b):
    foreign = world_b.guardian(phone='9222222222')
    StudentParent.objects.create(student=world.student, parent=foreign, is_primary=True)   # corrupt link
    assert rec.resolve_guardians(world.student, 5) == []


# ------------------------------------------------------------ consent

def test_no_consent_row_follows_the_school_flag(world):
    world.guardian()
    HubSettings.all_objects.filter(organization=world.org).update(assume_consent_for_transactional=False)
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    assert not sent('whatsapp')
    d = deliveries(ev, 'whatsapp').get()
    assert d.status == 'skipped' and d.error_code == 'no_consent'
    assert deliveries(ev, 'in_app').get().status == 'delivered'       # in-app needs no opt-in
    assert [x.error_code for x in deliveries(ev, 'sms')] == ['no_consent']   # fell through to sms: also no consent


def test_explicit_opt_in_beats_the_flag_and_opt_out_beats_everything(world):
    g = world.guardian()
    HubSettings.all_objects.filter(organization=world.org).update(assume_consent_for_transactional=False)
    rec.set_consent(g, 'whatsapp', 'opted_in', 'admission', clock.now())
    assert rec.consent_allows(engine.hub_settings(world.org), g, 'whatsapp') is True
    assert rec.consent_allows(engine.hub_settings(world.org), g, 'sms') is False
    HubSettings.all_objects.filter(organization=world.org).update(assume_consent_for_transactional=True)
    rec.set_consent(g, 'whatsapp', 'opted_out', 'parent_app', clock.now())
    assert rec.consent_allows(engine.hub_settings(world.org), g, 'whatsapp') is False
    assert rec.consent_allows(engine.hub_settings(world.org), g, 'sms') is True


def test_opt_out_is_respected_even_for_sev5(world):
    g = world.guardian(emergency=True)
    rec.set_consent(g, 'whatsapp', 'opted_out', 'whatsapp_stop', clock.now())
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    assert not sent('whatsapp') and sent('sms') and sent('voice')
    assert deliveries(ev, 'whatsapp').get().error_code == 'opted_out'


def test_stop_reply_opts_the_number_out_everywhere_and_cancels_queued(world, world_b):
    ga = world.guardian(phone='9333333333')
    gb = world_b.guardian(phone='9333333333')              # same number, another school
    ev = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    HubSettings.all_objects.filter(organization=world.org).update(enabled=True)
    assert engine.apply_status_update(StatusUpdate(provider='mock', kind='optout', phone='+91 93333 33333'))
    for g in (ga, gb):
        assert set(ChannelConsent.all_objects.filter(guardian=g, status='opted_out')
                   .values_list('channel', flat=True)) == {'whatsapp', 'sms', 'voice'}
    tick()
    assert not sent('whatsapp') and not sent('sms')


def test_stop_for_one_channel_only(world):
    g = world.guardian(phone='9444444444')
    engine.apply_status_update(StatusUpdate(provider='mock', kind='optout', phone='9444444444', channel='sms'))
    assert list(ChannelConsent.all_objects.filter(guardian=g, status='opted_out').values_list('channel', flat=True)) == ['sms']


# ------------------------------------------------------------ language

def test_language_guardian_choice_then_school_default_then_region_then_english(world):
    from notifications.models import GuardianNotificationPreference
    g = world.guardian()
    cfg = engine.hub_settings(world.org)
    assert rec.language_for(cfg, world.org, g) == 'en'                       # Korba, no state
    world.org.state = 'Chhattisgarh'
    assert rec.language_for(cfg, world.org, g) == 'hi'                       # region default
    cfg.default_language = 'en'
    assert rec.language_for(cfg, world.org, g) == 'en'                       # school default beats region
    GuardianNotificationPreference.all_objects.create(organization=world.org, guardian=g, language='hi')
    assert rec.language_for(cfg, world.org, g) == 'hi'                       # guardian beats school


def test_delivery_uses_hindi_text_for_a_hindi_guardian(world):
    from notifications.models import GuardianNotificationPreference
    g = world.guardian()
    GuardianNotificationPreference.all_objects.create(organization=world.org, guardian=g, language='hi')
    publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    tick()
    assert sent('whatsapp')[0]['language'] == 'hi' and 'फीस' in sent('whatsapp')[0]['body']


def test_preferred_channels_apply_to_low_severity_only(world):
    from notifications.models import GuardianNotificationPreference
    g = world.guardian(emergency=True)
    GuardianNotificationPreference.all_objects.create(organization=world.org, guardian=g,
                                                      preferred_channels=['sms'])
    low = publish('fee_due_soon', student=world.student, payload=dict(FEE), organization=world.org)
    assert not deliveries(low, 'whatsapp').exists()
    high = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                   organization=world.org)
    assert deliveries(high, 'whatsapp').exists()


def test_guardian_quiet_hours_hold_low_severity_messages(world):
    from datetime import time
    from notifications.models import GuardianNotificationPreference
    g = world.guardian()
    GuardianNotificationPreference.all_objects.create(organization=world.org, guardian=g,
                                                      quiet_start=time(9, 0), quiet_end=time(12, 0))
    ev = publish('bus_arriving', student=world.student, payload={'stop': 'X'}, organization=world.org)
    tick()
    d = deliveries(ev, 'whatsapp').get()
    assert d.status == 'held' and d.error_code == 'guardian_quiet_hours'


# ------------------------------------------------------------ tenants

def test_worker_never_crosses_schools(world, world_b):
    ga = world.guardian(phone='9555555551')
    gb = world_b.guardian(phone='9555555552')
    ea = publish('bus_arriving', student=world.student, payload={'stop': 'A'}, organization=world.org)
    eb = publish('bus_arriving', student=world_b.student, payload={'stop': 'B'}, organization=world_b.org)
    engine.run_once(organization=world_b.org)
    assert [s['to'] for s in sent()] == ['9555555552']
    assert deliveries(ea, 'whatsapp').get().status == 'queued'
    tick()
    assert sorted(s['to'] for s in sent()) == ['9555555551', '9555555552']
    assert all(d.organization_id == ea.organization_id for d in deliveries(ea))
    assert all(d.organization_id == eb.organization_id for d in deliveries(eb))


def test_publishing_for_a_student_of_another_school_is_refused(world, world_b):
    with pytest.raises(ValueError):
        publish('fee_due_soon', student=world_b.student, payload=dict(FEE), organization=world.org)


def test_call_task_class_teacher_is_per_school(world, world_b):
    assert rec.staff_for_role(world.org, 'class_teacher', world.student) == [world.teacher.user]
    assert rec.staff_for_role(world.org, 'class_teacher', world_b.student) == []
    assert world.principal.user in rec.staff_for_role(world.org, 'principal')
    assert world_b.principal.user not in rec.staff_for_role(world.org, 'principal')
    assert set(rec.staff_for_role(world.org, 'fee_desk')) == {world.accountant.user, world.principal.user}


def test_call_task_falls_back_to_principal_without_a_class_teacher(world):
    world.section.class_teacher = None
    world.section.save()
    world.guardian(emergency=True)
    ev = publish('child_absent_no_leave', student=world.student, payload={'date': '2026-12-16'},
                 organization=world.org)
    tick()
    for _ in range(4):
        tick(601)
    from notifications.models import CallTask
    t = CallTask.all_objects.get(event=ev, ladder_step=2)
    assert t.assigned_role == 'principal' and 'no class teacher' in t.reason
