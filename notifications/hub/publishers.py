"""
Publishers for the catalog events that features trigger in bulk or from signals. Each one is gated by
``HubSettings.enabled`` (returns None when the school is not on the hub, so the caller keeps its legacy path),
never raises into the caller's request, and sends no sensitive data (titles, exam names, amounts, receipt
numbers only).

    publish_circular(circular, grades=None, sections=None)   circular_published   (every targeted student's guardians)
    publish_exam_results(org, students, exam_name, key)       exam_result_published
    publish_fee_receipt(payment)                              fee_receipt          (from the FeePayment post_save hook)
    publish_pickup_delay(trip, bus_stop, minutes_late)        pickup_delay         (the helper)
    scan_pickup_delays(now, organization=None)                pickup_delay         (worker: buses that have not reached a stop)

``publish_pickup_delay`` is called by ``scan_pickup_delays`` from the worker (``engine.run_once``): a trip that is in
progress, whose stop has an expected time (``RouteStop.pickup_time`` / ``drop_time``), that no bus arrival has been
logged for, and where the bus has not already passed the stop. N is ``settings.NOTIFY_PICKUP_DELAY_MINUTES``
(default 10). One event per student and stop, so repeated passes are harmless.
"""
import logging

from django.conf import settings

from .bulk import publish_many
from .engine import hub_enabled

logger = logging.getLogger('kaksha.notify')


def _active_students(org):
    from academics.models import Student
    return Student.all_objects.filter(organization=org, status='active', deleted_at__isnull=True)


def _safe(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:
        logger.exception('hub publisher %s failed', getattr(fn, '__name__', 'fn'))
        return None


def circular_students(circular, grades=None, sections=None):
    """Students whose guardians a circular targets. 'all' and 'parents': the whole school;
    'specific_grades' needs grades/sections (circulars carry none today, so nobody is targeted by accident);
    'staff' and 'students': no guardian fan-out."""
    audience = getattr(circular, 'target_audience', 'all')
    qs = _active_students(circular.organization)
    if audience in ('all', 'parents'):
        return qs
    if audience == 'specific_grades':
        grades = list(grades or getattr(getattr(circular, 'target_grades', None), 'all', lambda: [])() or [])
        sections = list(sections or [])
        if sections:
            return qs.filter(current_section__in=sections)
        if grades:
            return qs.filter(current_section__grade__in=grades)
    return qs.none()


def publish_circular(circular, grades=None, sections=None):
    """Fan a published circular out to guardians in batches. -> summary dict, or None when the school is not on
    the hub (the legacy in-app/push path then applies) or on error."""
    org = circular.organization
    if not hub_enabled(org):
        return None
    return _safe(publish_many, 'circular_published', circular_students(circular, grades, sections),
                 payload={'circular_title': circular.title}, organization=org, subject_key=str(circular.pk),
                 source='circular')


def publish_exam_results(org, students, exam_name, key):
    """Results are out for these students. Never carries marks; parents open the app. ``key`` makes the
    announcement idempotent (e.g. the exam id)."""
    if not hub_enabled(org):
        return None
    return _safe(publish_many, 'exam_result_published', students, payload={'exam_name': exam_name},
                 organization=org, subject_key=str(key), source='exam_results')


def publish_fee_receipt(payment):
    """A fee payment succeeded: amount and receipt number only."""
    from . import publish
    fee = payment.student_fee
    student = fee.student
    org = student.organization
    if not hub_enabled(org):
        return None
    return _safe(publish, 'fee_receipt', student=student, organization=org, source='fee_receipt',
                 subject_key=str(payment.pk),
                 payload={'amount': f'{payment.amount:,.2f}', 'receipt_no': payment.receipt_number})


def pickup_delay_threshold():
    return int(getattr(settings, 'NOTIFY_PICKUP_DELAY_MINUTES', 10))


def publish_pickup_delay(trip, bus_stop, minutes_late):
    """The bus is more than N minutes late at a stop: tell the guardians of the students assigned there."""
    from academics.models import AcademicYear
    from transport.models import StudentStopAssignment
    org = trip.route.organization
    if minutes_late <= pickup_delay_threshold() or not hub_enabled(org):
        return None
    year = AcademicYear.all_objects.filter(organization_id=org.id, is_current=True).first()
    if year is None:
        return None
    qs = StudentStopAssignment.objects.filter(is_active=True, academic_year=year)
    qs = qs.filter(pickup_stop=bus_stop, pickup_route=trip.route) if trip.trip_type == 'pickup' else \
        qs.filter(drop_stop=bus_stop, drop_route=trip.route)
    students = [a.student for a in qs.select_related('student') if a.student.organization_id == org.id]
    return _safe(publish_many, 'pickup_delay', students,
                 payload={'stop': bus_stop.name, 'minutes_late': int(minutes_late)}, organization=org,
                 subject_key=f'{trip.id}:{bus_stop.id}', source='transport')


MAX_DELAY_MINUTES = 180      # a trip left "in progress" for hours is stale, not late: stay quiet


def scan_pickup_delays(now, organization=None):
    """Tell guardians when the bus is more than N minutes late at their child's stop and has not arrived yet.
    Returns the number of (trip, stop) pairs that were announced. Never raises."""
    from datetime import datetime, timedelta
    from transport.models import Trip, TripStopLog
    from . import hours as hours_mod
    threshold = pickup_delay_threshold()
    today = now.date()
    # Stop times are the school's local clock (not UTC), so the day is compared per school below.
    trips = Trip.objects.filter(status='in_progress', date__range=(today - timedelta(days=1), today + timedelta(days=1)))
    trips = trips.select_related('route__organization')
    if organization is not None:
        trips = trips.filter(route__organization=organization)
    announced = 0
    for trip in trips:
        try:
            org = trip.route.organization
            if not hub_enabled(org):
                continue
            local_now = hours_mod.local(hours_mod.get_hours(org), now)
            if trip.date != local_now.date():
                continue
            arrived = {log.route_stop_id for log in TripStopLog.objects.filter(trip=trip, arrival_time__isnull=False)}
            stops = list(trip.route.route_stops.select_related('bus_stop').order_by('sequence'))
            passed = max((rs.sequence for rs in stops if rs.pk in arrived), default=0)
            for rs in stops:
                due = rs.pickup_time if trip.trip_type == 'pickup' else rs.drop_time
                if due is None or rs.pk in arrived or rs.sequence < passed:
                    continue
                scheduled = datetime.combine(trip.date, due, tzinfo=local_now.tzinfo)
                late = (local_now - scheduled) / timedelta(minutes=1)
                if threshold < late <= MAX_DELAY_MINUTES and publish_pickup_delay(trip, rs.bus_stop, late) is not None:
                    announced += 1
        except Exception:
            logger.exception('pickup delay scan failed for trip %s', trip.pk)
    return announced
