"""Nurse module: immunisations, screenings, sick-bay visits, to-do; parent read-only."""
import datetime

import pytest
from django.utils import timezone

from health.models import HealthScreening, SickBayVisit, VaccinationRecord
from tenants.models import AuditLog
from .health_helpers import *  # noqa

TODAY = timezone.localdate()


def vac(sid):
    return f'/health/students/{sid}/vaccinations/'


@pytest.fixture
def world(org_a, org_b, make_client):
    section = make_section(org_a)
    student = make_student(org_a, section)
    return dict(
        student=student, section=section,
        nurse=make_client(org_a, 'nurse'), admin=make_client(org_a, 'school_admin'),
        teacher=teacher_client(org_a, make_client, class_teacher_for=section),
        parent=parent_client(org_a, make_client, student),
        other_parent=parent_client(org_a, make_client, make_student(org_a, make_section(org_a))),
        counsellor=make_client(org_a, 'counsellor'), clerk=make_client(org_a, 'clerk'),
        accountant=make_client(org_a, 'accountant'), nurse_b=make_client(org_b, 'nurse'),
    )


def test_nurse_records_immunisation_and_marks_given(world):
    n, sid = world['nurse'], world['student'].id
    r = n.post(vac(sid), {'vaccine_name': 'MMR', 'dose_number': 1, 'date_given': str(TODAY),
                          'next_due_date': str(TODAY + datetime.timedelta(days=180))}, format='json')
    assert r.status_code == 201 and r.data['next_due_date']
    r2 = n.post(vac(sid), {'vaccine_name': 'Polio', 'dose_number': 2,
                           'due_date': str(TODAY - datetime.timedelta(days=3))}, format='json')
    assert r2.status_code == 201
    p = n.patch(f'{vac(sid)}{r2.data["id"]}/', {'date_given': str(TODAY)}, format='json')
    assert p.status_code == 200 and p.data['date_given'] == str(TODAY)


def test_parent_reads_own_child_immunisations_only_read_only(world):
    sid = world['student'].id
    VaccinationRecord.objects.create(organization=world['student'].organization, student=world['student'],
                                     vaccine_name='BCG', date_given=TODAY)
    r = world['parent'].get(vac(sid))
    assert r.status_code == 200 and r.data[0]['vaccine_name'] == 'BCG'
    assert world['parent'].post(vac(sid), {'vaccine_name': 'X', 'date_given': str(TODAY)}, format='json').status_code == 403
    assert world['other_parent'].get(vac(sid)).status_code == 404
    assert world['parent'].get(f'/health/students/{sid}/screenings/').status_code == 403


@pytest.mark.parametrize('who', ['teacher', 'counsellor', 'clerk', 'accountant'])
def test_other_roles_blocked(world, who):
    sid = world['student'].id
    c = world[who]
    assert c.get(f'/health/students/{sid}/screenings/').status_code == 403
    assert c.post(f'/health/students/{sid}/screenings/', {}, format='json').status_code == 403
    assert c.get('/health/nurse/dashboard/').status_code == 403
    assert c.get('/health/students/').status_code == 403
    assert c.post(vac(sid), {'vaccine_name': 'X', 'date_given': str(TODAY)}, format='json').status_code in (403, 404)


def test_screening_crud_validation_and_bmi(world):
    n, sid = world['nurse'], world['student'].id
    url = f'/health/students/{sid}/screenings/'
    r = n.post(url, {'screening_type': 'growth', 'screened_on': str(TODAY), 'height_cm': '140.0',
                     'weight_kg': '35.0', 'result': 'normal'}, format='json')
    assert r.status_code == 201 and r.data['bmi'] == 17.9
    assert n.post(url, {'screening_type': 'bogus', 'screened_on': str(TODAY)}, format='json').status_code == 400
    assert n.post(url, {'screening_type': 'vision', 'screened_on': str(TODAY + datetime.timedelta(days=2))},
                  format='json').status_code == 400
    assert n.post(url, {'screening_type': 'growth', 'screened_on': str(TODAY), 'height_cm': '5'},
                  format='json').status_code == 400
    assert len(n.get(url).data) == 1
    assert n.delete(f'{url}?id={r.data["id"]}').status_code == 204
    assert HealthScreening.objects.count() == 0
    log = AuditLog.objects.filter(action='update', model_name__icontains='screening')
    assert log.exists()


def test_sickbay_visit_parent_notified_flag(world):
    n, sid = world['nurse'], world['student'].id
    r = n.post(f'/health/students/{sid}/sickbay/', {'complaint': 'Headache', 'action_taken': 'Rest'}, format='json')
    assert r.status_code == 201 and r.data['parent_informed'] is False
    d = n.get('/health/nurse/dashboard/').data
    assert len(d['visits_parent_not_informed']) == 1 and d['visits_today'] == 1
    p = n.patch(f'/health/students/{sid}/sickbay/{r.data["id"]}/', {'parent_informed': True}, format='json')
    assert p.status_code == 200 and p.data['parent_informed'] is True
    assert n.get('/health/nurse/dashboard/').data['visits_parent_not_informed'] == []
    bad = n.patch(f'/health/students/{sid}/sickbay/{r.data["id"]}/', {'complaint': 'x'}, format='json')
    assert bad.status_code == 400


def test_nurse_todo_overdue_logic(world):
    st, org = world['student'], world['student'].organization
    y = TODAY - datetime.timedelta(days=10)
    VaccinationRecord.objects.create(organization=org, student=st, vaccine_name='A', dose_number=1, due_date=y)  # overdue
    VaccinationRecord.objects.create(organization=org, student=st, vaccine_name='B', dose_number=1,
                                     due_date=TODAY + datetime.timedelta(days=5))  # upcoming
    VaccinationRecord.objects.create(organization=org, student=st, vaccine_name='C', dose_number=1,
                                     date_given=y - datetime.timedelta(days=100), next_due_date=y)  # next dose overdue
    VaccinationRecord.objects.create(organization=org, student=st, vaccine_name='D', dose_number=1,
                                     date_given=y - datetime.timedelta(days=100), next_due_date=y)
    VaccinationRecord.objects.create(organization=org, student=st, vaccine_name='D', dose_number=2,
                                     date_given=TODAY)  # D's next dose already given
    d = world['nurse'].get('/health/nurse/dashboard/').data
    assert sorted(x['vaccine_name'] for x in d['overdue_immunisations']) == ['A', 'C']
    assert d['upcoming_immunisations_30d'] == 1
    c = [x for x in d['overdue_immunisations'] if x['vaccine_name'] == 'C'][0]
    assert c['dose_number'] == 2 and c['days_overdue'] == 10
    assert world['admin'].get('/health/nurse/dashboard/').status_code == 200


def test_student_lookup_and_tenant_isolation(world):
    r = world['nurse'].get('/health/students/', {'search': world['student'].admission_number})
    assert r.status_code == 200 and len(r.data['results']) == 1
    assert set(r.data['results'][0]) == {'id', 'name', 'admission_number', 'class'}
    assert world['nurse_b'].get('/health/students/', {'search': world['student'].admission_number}).data['results'] == []
    sid = world['student'].id
    assert world['nurse_b'].get(f'/health/students/{sid}/screenings/').status_code in (403, 404)
    assert world['nurse_b'].post(vac(sid), {'vaccine_name': 'X', 'date_given': str(TODAY)}, format='json').status_code in (403, 404)
