"""H6 / 3.6b / 3.6c: health module soft-delete filters, vaccination overdue definition, guardian end dates."""
from datetime import date, timedelta

import pytest
from django.utils import timezone

from academics.models import StudentParent
from health.models import SickBayVisit, VaccinationRecord
from health.services import parent_contacts
from .health_helpers import *  # noqa
from .test_health_access import _trip

pytestmark = pytest.mark.django_db


def _delete(student):
    type(student).all_objects.filter(pk=student.pk).update(deleted_at=timezone.now())


def test_emergency_list_hides_soft_deleted_students(org_a, make_client):
    section = make_section(org_a)
    keep, gone = make_student(org_a, section), make_student(org_a, section)
    _delete(gone)
    admin = make_client(org_a, 'school_admin')
    r = admin.get(f'/health/classes/{section.id}/emergency-list/')
    assert r.status_code == 200
    assert [s['student_id'] for s in r.json()['students']] == [str(keep.id)]


def test_trip_summary_hides_soft_deleted_students(org_a, make_client):
    section = make_section(org_a)
    st = make_student(org_a, section)
    trip = _trip(org_a, st)
    admin = make_client(org_a, 'school_admin')
    assert len(admin.get(f'/health/trip/{trip.id}/emergency-summary/').json()['students']) == 1
    _delete(st)
    assert admin.get(f'/health/trip/{trip.id}/emergency-summary/').json()['students'] == []


def test_overview_ignores_deleted_and_counts_overdue_like_the_nurse(org_a, make_client):
    section = make_section(org_a)
    live, gone = make_student(org_a, section), make_student(org_a, section)
    today = timezone.localdate()
    # overdue: never given, due yesterday (live + deleted student)
    VaccinationRecord.objects.create(organization=org_a, student=live, vaccine_name='MMR', dose_number=1,
                                     due_date=today - timedelta(days=3))
    VaccinationRecord.objects.create(organization=org_a, student=gone, vaccine_name='MMR', dose_number=1,
                                     due_date=today - timedelta(days=3))
    # given, next dose still in the future: NOT overdue
    VaccinationRecord.objects.create(organization=org_a, student=live, vaccine_name='Polio', dose_number=1,
                                     date_given=today - timedelta(days=10), next_due_date=today + timedelta(days=30))
    # given, next dose date passed with nothing later: overdue
    VaccinationRecord.objects.create(organization=org_a, student=live, vaccine_name='DPT', dose_number=1,
                                     date_given=today - timedelta(days=100), next_due_date=today - timedelta(days=1))
    _delete(gone)
    admin = make_client(org_a, 'school_admin')
    body = admin.get('/health/overview/').json()
    assert body['students_total'] == 1
    assert body['overdue_vaccinations'] == 2
    nurse = make_client(org_a, 'nurse').get('/health/nurse/dashboard/').json()
    assert nurse['overdue_count'] == body['overdue_vaccinations']


def test_nurse_upcoming_count_skips_deleted(org_a, make_client):
    section = make_section(org_a)
    live, gone = make_student(org_a, section), make_student(org_a, section)
    soon = timezone.localdate() + timedelta(days=5)
    for s in (live, gone):
        VaccinationRecord.objects.create(organization=org_a, student=s, vaccine_name='HepB', dose_number=1,
                                         due_date=soon)
    _delete(gone)
    body = make_client(org_a, 'nurse').get('/health/nurse/dashboard/').json()
    assert body['upcoming_immunisations_30d'] == 1


def test_parent_not_informed_filter_applies_before_slicing(org_a, make_client):
    section = make_section(org_a)
    st = make_student(org_a, section)
    now = timezone.now()
    # 35 newer informed visits, then 3 older uninformed visits
    for i in range(35):
        SickBayVisit.objects.create(organization=org_a, student=st, visited_at=now - timedelta(minutes=i),
                                    complaint=f'ok{i}', parent_informed=True)
    for i in range(3):
        SickBayVisit.objects.create(organization=org_a, student=st, visited_at=now - timedelta(hours=5, minutes=i),
                                    complaint=f'late{i}', parent_informed=False)
    body = make_client(org_a, 'nurse').get('/health/nurse/dashboard/').json()
    assert len(body['visits_parent_not_informed']) == 3
    assert len(body['recent_visits']) == 15


def test_parent_contacts_future_end_date_still_current(org_a):
    section = make_section(org_a)
    st = make_student(org_a, section)
    today = timezone.localdate()
    future, today_end, past, open_ = (make_parent(org_a, first_name=n) for n in ('Future', 'Today', 'Past', 'Open'))
    for p, end in ((future, today + timedelta(days=400)), (today_end, today), (past, today - timedelta(days=1)),
                   (open_, None)):
        ln = link(st, p, primary=False)
        ln.end_date = end
        ln.save()
    names = {c['name'].split()[0] for c in parent_contacts(st)}
    assert names == {'Future', 'Open'}


def test_trip_summary_design_choice_nurse_denied(org_a, make_client):
    """3.6a left unchanged on purpose: the nurse is not part of the trip summary audience."""
    section = make_section(org_a)
    trip = _trip(org_a, make_student(org_a, section))
    assert make_client(org_a, 'nurse').get(f'/health/trip/{trip.id}/emergency-summary/').status_code == 403
    from health.views import TripEmergencySummaryView
    assert 'nurse' in TripEmergencySummaryView.__doc__.lower()


def test_clean_char_field_rejects_html_only_when_blank_not_allowed():
    from rest_framework import serializers
    from health.serializers import CleanCharField
    strict = CleanCharField(max_length=50, allow_blank=False)
    with pytest.raises(serializers.ValidationError):
        strict.run_validation('<b></b>')
    with pytest.raises(serializers.ValidationError):
        strict.run_validation('<i> </i>')
    assert strict.run_validation('<b>Nuts</b>') == 'Nuts'
    lenient = CleanCharField(max_length=50, allow_blank=True)
    assert lenient.run_validation('<b></b>') == ''


def test_allergy_html_only_name_is_400(org_a, make_client):
    section = make_section(org_a)
    st = make_student(org_a, section)
    admin = make_client(org_a, 'school_admin')
    r = admin.put(f'/health/students/{st.id}/record/',
                  {'allergies': [{'name': '<b></b>', 'severity': 'mild'}]}, format='json')
    assert r.status_code == 400
