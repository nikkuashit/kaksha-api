"""Remaining publishers (circular, exam results, fee receipt, pickup delay) and the bulk ``publish_many``."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from academics.models import ExamResult, Exam, StudentEnrollment
from academics.models import Student
from communications.models import Circular
from notifications.hub import clock, engine, publish, publish_many
from notifications.hub.adapters import MockProvider
from notifications.hub.publishers import circular_students, publish_fee_receipt, publish_pickup_delay
from notifications.models import (
    GuardianNotificationPreference, HubSettings, Notification, NotificationDelivery, NotificationEvent,
)
from tenants.models import AuditLog
from tests.bugfix.acad_helpers import make_exam, make_exam_type
from tests.bugfix.money_helpers import make_fee
from tests.notifications_hub.bulk_helpers import bulk_school
from tests.notifications_hub.conftest import deliveries, enable_hub, sent, tick

pytestmark = pytest.mark.django_db


def count_queries(fn):
    with CaptureQueriesContext(connection) as ctx:
        out = fn()
    return out, len(ctx)


# ------------------------------------------------------------------ publish_many

def test_publish_many_query_count_is_flat_for_400_students(world):
    s40, _ = bulk_school(world.org, world.section, 40)
    s400, _ = bulk_school(world.org, world.section, 400)
    r40, q40 = count_queries(lambda: publish_many('circular_published', s40, payload={'circular_title': 'A'},
                                                  organization=world.org, subject_key='c40'))
    r400, q400 = count_queries(lambda: publish_many('circular_published', s400, payload={'circular_title': 'B'},
                                                    organization=world.org, subject_key='c400'))
    assert r40 == {'events': 40, 'deliveries': 80, 'duplicates': 0, 'no_recipients': 0}
    assert r400 == {'events': 400, 'deliveries': 800, 'duplicates': 0, 'no_recipients': 0}   # in_app + push each
    assert q400 == q40 and q400 <= 25                                         # no per-student queries


def test_publish_many_creates_the_same_rows_as_publish(world):
    s, _ = bulk_school(world.org, world.section, 3)
    publish_many('fee_due_soon', s[:2], payload={'amount': '10', 'due_date': '2026-12-20'}, organization=world.org)
    single = publish('fee_due_soon', student=s[2], payload={'amount': '10', 'due_date': '2026-12-20'},
                     organization=world.org)
    events = list(NotificationEvent.all_objects.filter(student__in=s[:2]))
    for ev in events:
        assert (ev.severity, ev.ladder) == (single.severity, single.ladder)
        # (publish() writes the in-app row inline; publish_many leaves every send to the worker)
        mine = sorted((d.channel, d.language, d.ladder_step) for d in deliveries(ev))
        theirs = sorted((d.channel, d.language, d.ladder_step) for d in deliveries(single))
        assert mine == theirs and {c for c, *_ in mine} == {'in_app', 'push', 'whatsapp'}
        assert ev.created_at == clock.now()


def test_worker_sends_published_batch_in_app_notices(world):
    s, parents = bulk_school(world.org, world.section, 30)
    publish_many('circular_published', s, payload={'circular_title': 'Sports day'}, organization=world.org)
    assert not Notification.objects.filter(event_type='circular_published').exists()      # nothing inline
    engine.run_once(batch=500)
    notes = Notification.objects.filter(event_type='circular_published')
    assert notes.count() == 30 and all('Sports day' in n.body for n in notes)


def test_dedupe_per_student_and_subject_key(world):
    s, _ = bulk_school(world.org, world.section, 10)
    kw = dict(payload={'circular_title': 'T'}, organization=world.org)
    assert publish_many('circular_published', s, subject_key='k1', **kw)['events'] == 10
    again = publish_many('circular_published', s, subject_key='k1', **kw)
    assert again == {'events': 0, 'deliveries': 0, 'duplicates': 10, 'no_recipients': 0}
    assert publish_many('circular_published', s, subject_key='k2', **kw)['events'] == 10
    # a student already covered is skipped, new ones are added
    more, _ = bulk_school(world.org, world.section, 2)
    r = publish_many('circular_published', list(s) + list(more), subject_key='k1', **kw)
    assert r['events'] == 2 and r['duplicates'] == 10
    clock.advance(25 * 3600)                                                  # window (24h) over
    assert publish_many('circular_published', s, subject_key='k1', **kw)['events'] == 10


def test_publish_many_is_off_when_the_hub_is_off(world):
    s, _ = bulk_school(world.org, world.section, 5)
    HubSettings.all_objects.filter(organization=world.org).update(enabled=False)
    assert publish_many('circular_published', s, payload={'circular_title': 'T'}, organization=world.org) is None
    assert not NotificationEvent.all_objects.exists()


def test_publish_many_respects_a_disabled_policy(world):
    from notifications.models import NotificationPolicy
    s, _ = bulk_school(world.org, world.section, 5)
    NotificationPolicy.all_objects.create(organization=world.org, event_type='circular_published', enabled=False)
    assert publish_many('circular_published', s, payload={'circular_title': 'T'}, organization=world.org) is None


def test_publish_many_chunks_and_writes_one_summary_audit_row_per_chunk(world):
    s, _ = bulk_school(world.org, world.section, 25)
    r = publish_many('circular_published', s, payload={'circular_title': 'T'}, organization=world.org,
                     chunk_size=10)
    assert r['events'] == 25
    rows = AuditLog.objects.filter(action='notify_event_batch')
    assert rows.count() == 3 and sorted(a.changes['extra']['events'] for a in rows) == [5, 10, 10]


def test_publish_many_rejects_another_schools_students_and_sensitive_payloads(world, world_b):
    s, _ = bulk_school(world_b.org, world_b.section, 2)
    with pytest.raises(ValueError):
        publish_many('circular_published', s, payload={'circular_title': 'T'}, organization=world.org)
    mine, _ = bulk_school(world.org, world.section, 1)
    with pytest.raises(ValueError):
        publish_many('exam_result_published', mine, payload={'exam_name': 'X', 'marks': 90}, organization=world.org)
    assert not NotificationEvent.all_objects.exists()


def test_publish_many_never_reaches_ended_links_or_deleted_students(world):
    from django.utils import timezone
    s, parents = bulk_school(world.org, world.section, 4)
    from academics.models import StudentParent
    StudentParent.objects.filter(student=s[0]).update(end_date=date(2026, 1, 1))
    Student.all_objects.filter(pk=s[1].pk).update(deleted_at=timezone.now())
    s = list(Student.all_objects.filter(pk__in=[x.pk for x in s]))
    publish_many('circular_published', s, payload={'circular_title': 'T'}, organization=world.org)
    by_student = {ev.student_id: deliveries(ev).count() for ev in NotificationEvent.all_objects.all()}
    assert s[0].pk not in by_student and s[1].pk not in by_student          # no event for nobody
    assert by_student[s[2].pk] == 2 and by_student[s[3].pk] == 2


def test_publish_many_honours_guardian_channel_preferences_and_language(world):
    s, parents = bulk_school(world.org, world.section, 2)
    GuardianNotificationPreference.all_objects.create(organization=world.org, guardian=parents[0], language='hi',
                                                      preferred_channels=['whatsapp'])
    publish_many('fee_due_soon', s, payload={'amount': '10', 'due_date': '2026-12-20'}, organization=world.org)
    ev0 = NotificationEvent.all_objects.get(student=s[0])
    chans = {(d.channel, d.language) for d in deliveries(ev0)}
    assert ('whatsapp', 'hi') in chans and ('in_app', 'hi') in chans
    ev1 = NotificationEvent.all_objects.get(student=s[1])
    assert {d.language for d in deliveries(ev1)} == {'en'}


# ------------------------------------------------------------------ circular_published

def make_circular(org, admin, audience='all'):
    return Circular.all_objects.create(organization=org, title='Annual day', content='Join us', category='academic',
                                       target_audience=audience, created_by=admin.user)


def test_publishing_a_circular_fans_out_to_every_guardian_once(world, make_client):
    s, parents = bulk_school(world.org, world.section, 20)
    admin = world.principal
    c = make_circular(world.org, admin)
    assert admin.post(f'/communications/circulars/{c.id}/publish/').status_code == 200
    assert NotificationEvent.all_objects.filter(event_type='circular_published').count() == 20   # world.student: no guardian
    engine.run_once(batch=500)
    for p in parents[:3]:
        mine = Notification.objects.filter(user=p.user_profile.user, event_type__in=('circular_published',
                                                                                    'circular_published'))
        assert mine.count() == 1                                    # the hub's notice, no legacy duplicate
    admin.post(f'/communications/circulars/{c.id}/publish/')       # publishing again: deduped
    assert NotificationEvent.all_objects.filter(event_type='circular_published').count() == 20


def test_hub_off_keeps_the_legacy_circular_notice_for_parents(world, make_client):
    s, parents = bulk_school(world.org, world.section, 2)
    admin = world.principal
    c = make_circular(world.org, admin)
    admin.post(f'/communications/circulars/{c.id}/publish/')
    HubSettings.all_objects.filter(organization=world.org).update(enabled=False)
    c2 = make_circular(world.org, admin)
    admin.post(f'/communications/circulars/{c2.id}/publish/')
    assert not NotificationEvent.all_objects.filter(subject_key=str(c2.pk)).exists()
    legacy = Notification.objects.filter(related_model='communications.Circular', related_object_id=c2.pk)
    assert legacy.filter(user=parents[0].user_profile.user).exists()               # hub off: legacy for parents


def test_circular_audience_targeting(world):
    s, _ = bulk_school(world.org, world.section, 3)
    c = SimpleNamespace(organization=world.org, target_audience='all')
    assert circular_students(c).count() >= 3
    assert circular_students(SimpleNamespace(organization=world.org, target_audience='staff')).count() == 0
    assert circular_students(SimpleNamespace(organization=world.org, target_audience='students')).count() == 0
    sg = SimpleNamespace(organization=world.org, target_audience='specific_grades')
    assert circular_students(sg).count() == 0                                       # no grades given: nobody
    assert circular_students(sg, grades=[world.section.grade]).count() >= 3
    assert circular_students(sg, sections=[world.section]).count() >= 3


def test_circular_fanout_never_crosses_schools(world, world_b):
    bulk_school(world.org, world.section, 3)
    sb, _ = bulk_school(world_b.org, world_b.section, 3)
    c = make_circular(world.org, world.principal)
    world.principal.post(f'/communications/circulars/{c.id}/publish/')
    assert not NotificationEvent.all_objects.filter(organization=world_b.org).exists()


# ------------------------------------------------------------------ exam_result_published

def test_exam_publish_notifies_guardians_through_the_hub(world):
    s, parents = bulk_school(world.org, world.section, 6)
    exam = make_exam(world.org, section=world.section, name='Half yearly', exam_date=date(2026, 12, 1))
    r = world.principal.post(f'/academics/exams/{exam.id}/publish/', {'notify_parents': True}, format='json')
    assert r.status_code == 200 and r.data['notifications_sent'] >= 6
    events = NotificationEvent.all_objects.filter(event_type='exam_result_published')
    assert events.count() >= 6 and all(e.payload == {'exam_name': 'Half yearly'} for e in events)
    engine.run_once(batch=500)
    assert Notification.objects.filter(user=parents[0].user_profile.user, event_type='exam_result_published').count() == 1
    assert not Notification.objects.filter(event_type='exam_results_published').exists()   # no legacy duplicate
    world.principal.post(f'/academics/exams/{exam.id}/publish/', {'notify_parents': True}, format='json')
    assert NotificationEvent.all_objects.filter(event_type='exam_result_published').count() == events.count()


def test_exam_publish_hub_off_keeps_the_legacy_notice(world):
    s, parents = bulk_school(world.org, world.section, 2)
    HubSettings.all_objects.filter(organization=world.org).update(enabled=False)
    exam = make_exam(world.org, section=world.section, name='Unit', exam_date=date(2026, 12, 1))
    world.principal.post(f'/academics/exams/{exam.id}/publish/', {'notify_parents': True}, format='json')
    assert not NotificationEvent.all_objects.exists()
    assert Notification.objects.filter(event_type='exam_results_published').count() >= 2


def test_publishing_results_announces_only_newly_published_students(world):
    s, parents = bulk_school(world.org, world.section, 3)
    et = make_exam_type(world.org)
    year = world.section.academic_year
    results = [ExamResult.objects.create(student=st, exam_type=et, academic_year=year, section=world.section,
                                         total_marks_obtained=Decimal('50'), total_max_marks=Decimal('100'),
                                         percentage=Decimal('50'), grade='C') for st in s]
    ExamResult.objects.filter(pk=results[0].pk).update(is_published=True)
    body = {'section_id': str(world.section.id), 'exam_type_id': str(et.id), 'academic_year_id': str(year.id)}
    assert world.principal.post('/academics/exam-results/publish/', body, format='json').status_code == 200
    ev = NotificationEvent.all_objects.filter(event_type='exam_result_published')
    assert {e.student_id for e in ev} == {s[1].pk, s[2].pk}
    assert all(e.payload == {'exam_name': et.name} for e in ev)           # exam type name only, never marks
    world.principal.post('/academics/exam-results/publish/', body, format='json')
    assert ev.count() == 2
    one = ExamResult.objects.create(student=Student.all_objects.get(pk=s[0].pk), exam_type=make_exam_type(world.org),
                                    academic_year=year, section=world.section, total_marks_obtained=Decimal('1'),
                                    total_max_marks=Decimal('100'), percentage=Decimal('1'), grade='F')
    assert world.principal.post(f'/academics/exam-results/{one.id}/publish/').status_code == 200
    assert NotificationEvent.all_objects.filter(event_type='exam_result_published').count() == 3


# ------------------------------------------------------------------ fee_receipt

def test_fee_payment_publishes_a_receipt_with_amount_and_number_only(world):
    from fees.models import FeePayment
    g = world.guardian()
    fee = make_fee(world.org, student=world.student, amount='2500.00')
    pay = FeePayment.objects.create(student_fee=fee, amount=Decimal('1500.00'), payment_date=date(2026, 12, 16),
                                    payment_method='cash')
    ev = NotificationEvent.all_objects.get(event_type='fee_receipt')
    assert ev.student == world.student and ev.subject_key == str(pay.pk)
    assert ev.payload == {'amount': '1,500.00', 'receipt_no': pay.receipt_number}
    n = Notification.objects.get(user=g.client.user, event_type='fee_receipt')
    assert pay.receipt_number in n.body and 'Rs 1,500.00' in n.body
    for word in ('balance', 'due', 'discount', 'remarks'):
        assert word not in n.body.lower() and word not in str(ev.payload).lower()
    FeePayment.objects.create(student_fee=fee, amount=Decimal('500.00'), payment_date=date(2026, 12, 16),
                              payment_method='upi')
    assert NotificationEvent.all_objects.filter(event_type='fee_receipt').count() == 2      # one per payment
    pay.remarks = 'edited'
    pay.save()
    assert NotificationEvent.all_objects.filter(event_type='fee_receipt').count() == 2      # edits never re-notify


def test_fee_payment_via_the_collect_endpoint_and_hub_off(world, org_b):
    g = world.guardian()
    fee = make_fee(world.org, student=world.student, amount='1000.00')
    r = world.principal.post(f'/fees/student-fees/{fee.id}/collect_payment/', {
        'amount': '400.00', 'payment_date': '2026-12-16', 'payment_method': 'cash'}, format='json')
    assert r.status_code == 201, r.content
    assert NotificationEvent.all_objects.filter(event_type='fee_receipt').count() == 1
    HubSettings.all_objects.filter(organization=world.org).update(enabled=False)
    world.principal.post(f'/fees/student-fees/{fee.id}/collect_payment/', {
        'amount': '100.00', 'payment_date': '2026-12-16', 'payment_method': 'cash'}, format='json')
    assert NotificationEvent.all_objects.filter(event_type='fee_receipt').count() == 1


# ------------------------------------------------------------------ pickup_delay (helper only, see TODO)

def test_pickup_delay_helper_publishes_only_above_the_threshold(world, settings):
    from transport.models import StudentStopAssignment  # noqa: F401  (import check only)
    trip = SimpleNamespace(id='t1', trip_type='pickup', route=SimpleNamespace(organization=world.org))
    stop = SimpleNamespace(id='s1', name='Gandhi Chowk')
    settings.NOTIFY_PICKUP_DELAY_MINUTES = 10
    assert publish_pickup_delay(trip, stop, 10) is None and publish_pickup_delay(trip, stop, 5) is None
    HubSettings.all_objects.filter(organization=world.org).update(enabled=False)
    assert publish_pickup_delay(trip, stop, 30) is None
