"""Leaderboard, auto assignment and event result publishing."""
import random
from collections import defaultdict

from django.db import transaction
from django.db.models import Count, Q, Sum

from academics.models import Student
from .models import EventEntry, House, HousePointEntry, StudentHouse


def leaderboard(organization, date_from=None, date_to=None):
    """Active houses ranked by points (ties share a rank)."""
    entry_filter = Q()
    if date_from:
        entry_filter &= Q(point_entries__date__gte=date_from)
    if date_to:
        entry_filter &= Q(point_entries__date__lte=date_to)
    qs = House.all_objects.filter(organization=organization, is_active=True).annotate(
        total_points=Sum('point_entries__points', filter=entry_filter),
    )
    # Counted apart: joining members and entries in one query multiplies the sums.
    member_counts = dict(StudentHouse.all_objects.filter(organization=organization, student__deleted_at__isnull=True)
                         .values_list('house_id').annotate(n=Count('id')))
    rows = [{
        'id': str(h.pk), 'name': h.name, 'colour': h.colour, 'motto': h.motto,
        'points': h.total_points or 0, 'members': member_counts.get(h.pk, 0),
    } for h in qs]
    rows.sort(key=lambda r: (-r['points'], r['name']))
    rank, prev = 0, None
    for i, r in enumerate(rows, 1):
        if r['points'] != prev:
            rank, prev = i, r['points']
        r['rank'] = rank
    return rows


def auto_assign(organization, students, houses, seed=None, by_gender=True):
    """
    Spread ``students`` (unassigned) over ``houses`` so every house keeps an
    equal share, per gender when ``by_gender``. Existing members count toward
    each house's tally. Returns [(student, house)] (nothing is saved).
    """
    rng = random.Random(seed)
    houses = list(houses)
    counts = defaultdict(lambda: defaultdict(int))  # bucket -> house_id -> n
    totals = defaultdict(int)
    for sh in StudentHouse.all_objects.filter(
            organization=organization, house__in=houses, student__deleted_at__isnull=True).select_related('student'):
        counts[sh.student.gender if by_gender else 'all'][sh.house_id] += 1
        totals[sh.house_id] += 1
    students = list(students)
    rng.shuffle(students)
    plan = []
    for s in students:
        bucket = s.gender if by_gender else 'all'
        low = min((counts[bucket][h.pk], totals[h.pk]) for h in houses)
        choices = [h for h in houses if (counts[bucket][h.pk], totals[h.pk]) == low]
        house = rng.choice(choices)
        counts[bucket][house.pk] += 1
        totals[house.pk] += 1
        plan.append((s, house))
    return plan


@transaction.atomic
def publish_results(event, awarded_by=None):
    """
    Turn positions into house points. Idempotent: the event's earlier ledger
    rows are replaced. Participants with no house are reported, not scored.
    """
    event.point_entries.all().delete()
    scheme = {str(k): int(v) for k, v in (event.points_scheme or {}).items()}
    awarded, no_house, inactive_house = [], [], []
    houses = {sh.student_id: sh.house for sh in StudentHouse.all_objects.filter(
        student__in=event.entries.values('student')).select_related('house')}
    for entry in event.entries.filter(student__deleted_at__isnull=True).select_related('student'):
        if entry.position:
            pts = scheme.get(str(entry.position), 0)
            reason = f"{event.name}: position {entry.position}"
        else:
            pts = event.participation_points
            reason = f"{event.name}: participation"
        if not pts:
            continue
        house = houses.get(entry.student_id)
        if house is None:
            no_house.append(str(entry.student_id))
            continue
        if not house.is_active:
            inactive_house.append(str(entry.student_id))
            continue
        HousePointEntry.objects.create(
            organization=event.organization, house=house, points=pts, reason=reason,
            date=event.date, event=event, student=entry.student, awarded_by=awarded_by)
        awarded.append({'student': str(entry.student_id), 'house': house.name, 'points': pts})
    event.results_published = True
    event.save(update_fields=['results_published', 'updated_at'])
    return {'awarded': awarded, 'students_without_house': no_house,
            'students_in_inactive_house': inactive_house,
            'total_points': sum(a['points'] for a in awarded)}
