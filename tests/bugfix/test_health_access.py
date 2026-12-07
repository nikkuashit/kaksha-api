"""Role matrix, isolation and parent cut-off for the health app."""
import pytest
from django.utils import timezone

from health.models import SickBayVisit, StudentHealthRecord, VaccinationRecord
from .health_helpers import *  # noqa

SECRETS = ('POLICY-INS-777', 'INTERNAL-NOTE-XYZ', 'SecretMed')


def rec(sid):
    return f'/health/students/{sid}/record/'


@pytest.fixture
def world(org_a, make_client):
    section = make_section(org_a)
    student = make_student(org_a, section)
    other_section = make_section(org_a)
    full_record(student)
    return dict(
        section=section, student=student, other_section=other_section,
        admin=make_client(org_a, 'school_admin'),
        class_teacher=teacher_client(org_a, make_client, class_teacher_for=section),
        subject_teacher=teacher_client(org_a, make_client, subject_for=section),
        other_staff=make_client(org_a, 'school_staff'),
        parent=parent_client(org_a, make_client, student),
        student_user=make_client(org_a, 'student'),
        driver=make_client(org_a, 'driver'),
    )


# ---- read matrix ----------------------------------------------------------

def test_admin_reads_full(world):
    r = world['admin'].get(rec(world['student'].id))
    assert r.status_code == 200
    assert r.data['insurance_note'] == 'POLICY-INS-777'
    assert r.data['notes_for_staff'] == 'INTERNAL-NOTE-XYZ'
    assert r.data['regular_medication'][0]['name'] == 'SecretMed'


@pytest.mark.parametrize('who', ['class_teacher', 'subject_teacher'])
def test_teacher_reads_summary_only(world, who):
    r = world[who].get(rec(world['student'].id))
    assert r.status_code == 200
    body = str(r.data)
    for secret in SECRETS:
        assert secret not in body
    assert 'insurance_note' not in r.data and 'notes_for_staff' not in r.data
    assert 'regular_medication' not in r.data
    assert [a['name'] for a in r.data['severe_allergies']] == ['Peanuts']  # mild one hidden
    assert [c['name'] for c in r.data['conditions_needing_action']] == ['Asthma']
    assert r.data['emergency_instructions'] == 'Use the epipen'
    assert r.data['parent_consent_to_treat'] is True
    assert 'Dust' not in body and 'Eczema' not in body


@pytest.mark.parametrize('who', ['other_staff', 'student_user', 'driver'])
def test_others_blocked_from_record(world, who):
    c = world[who]
    assert c.get(rec(world['student'].id)).status_code == 403
    assert c.patch(rec(world['student'].id), {'dietary_notes': 'x'}, format='json').status_code == 403


def test_teacher_of_other_section_blocked(org_a, make_client, world):
    t = teacher_client(org_a, make_client, class_teacher_for=world['other_section'])
    assert t.get(rec(world['student'].id)).status_code == 403


def test_teacher_cannot_write(world):
    for who in ('class_teacher', 'subject_teacher'):
        r = world[who].patch(rec(world['student'].id), {'dietary_notes': 'x'}, format='json')
        assert r.status_code == 403


def test_unauthenticated_blocked(anon_client, world):
    assert anon_client.get(rec(world['student'].id)).status_code in (401, 403)


def test_parent_reads_own_child_without_internal_notes(world):
    r = world['parent'].get(rec(world['student'].id))
    assert r.status_code == 200
    assert 'INTERNAL-NOTE-XYZ' not in str(r.data) and 'notes_for_staff' not in r.data
    assert r.data['regular_medication'][0]['name'] == 'SecretMed'  # their own data
    r2 = world['parent'].get(f"/health/my-children/{world['student'].id}/record/")
    assert r2.status_code == 200


def test_parent_of_other_child_blocked(org_a, make_client, world):
    other_child = make_student(org_a, world['section'])
    full_record(other_child)
    stranger = parent_client(org_a, make_client, other_child)
    for url in (rec(world['student'].id), f"/health/my-children/{world['student'].id}/record/"):
        assert stranger.get(url).status_code == 404
        assert stranger.patch(url, {'dietary_notes': 'hax'}, format='json').status_code == 404
    assert stranger.get(f"/health/students/{world['student'].id}/vaccinations/").status_code == 404
    assert stranger.get(f"/health/students/{world['student'].id}/sickbay/").status_code == 404


def test_admin_cannot_use_my_children_endpoint(world):
    assert world['admin'].get(f"/health/my-children/{world['student'].id}/record/").status_code == 404


# ---- parent cut-off -------------------------------------------------------

def test_end_dated_guardian_blocked(org_a, make_client):
    st = make_student(org_a)
    c = parent_client(org_a, make_client, st, end_date=timezone.localdate() - timedelta(days=1))
    assert c.get(rec(st.id)).status_code == 404
    assert c.patch(rec(st.id), {'dietary_notes': 'x'}, format='json').status_code == 404


def test_portal_access_off_blocked(org_a, make_client):
    st = make_student(org_a)
    c = parent_client(org_a, make_client, st, portal_access=False)
    assert c.get(rec(st.id)).status_code == 404


def test_inactive_parent_blocked(org_a, make_client):
    st = make_student(org_a)
    c = parent_client(org_a, make_client, st)
    c.parent.is_active = False
    c.parent.save()
    assert c.get(rec(st.id)).status_code == 404


def test_cutoff_is_live_not_cached(org_a, make_client):
    st = make_student(org_a)
    c = parent_client(org_a, make_client, st)
    assert c.get(rec(st.id)).status_code == 200
    c.link.portal_access = False
    c.link.save()
    assert c.get(rec(st.id)).status_code == 404


# ---- isolation across schools --------------------------------------------

def test_cross_school_never_visible(org_a, org_b, make_client):
    st_b = make_student(org_b)
    full_record(st_b)
    admin_a = make_client(org_a, 'school_admin')
    assert admin_a.get(rec(st_b.id)).status_code == 404
    assert admin_a.patch(rec(st_b.id), {'dietary_notes': 'x'}, format='json').status_code == 404
    assert admin_a.post(f'/health/students/{st_b.id}/verify/').status_code == 404
    assert admin_a.get(f'/health/students/{st_b.id}/vaccinations/').status_code == 404
    forged = make_client(org_a, 'school_admin', header_org=org_b)
    assert forged.get(rec(st_b.id)).status_code in (403, 404)
    assert forged.get(rec(st_b.id)).status_code != 200


def test_parent_linked_to_other_school_student_blocked(org_a, org_b, make_client):
    st_b = make_student(org_b)
    c = make_client(org_a, 'parent')
    p = make_parent(org_a, profile=c.profile)
    link(st_b, p)  # forged cross-school link
    assert c.get(rec(st_b.id)).status_code == 404


def test_overview_is_school_scoped(org_a, org_b, make_client):
    full_record(make_student(org_b))
    r = make_client(org_a, 'school_admin').get('/health/overview/')
    assert r.status_code == 200 and r.data['students_total'] == 0


# ---- vaccinations / sickbay ----------------------------------------------

def test_vaccination_matrix(world):
    sid = world['student'].id
    url = f'/health/students/{sid}/vaccinations/'
    body = {'vaccine_name': 'MMR', 'dose_number': 1, 'date_given': '2024-01-05'}
    assert world['admin'].post(url, body, format='json').status_code == 201
    vid = VaccinationRecord.objects.get().id
    assert world['admin'].get(url).status_code == 200
    r = world['parent'].get(url)
    assert r.status_code == 200 and r.data[0]['vaccine_name'] == 'MMR'
    assert world['parent'].post(url, body, format='json').status_code == 403
    assert world['parent'].delete(f'{url}?id={vid}').status_code == 403
    for who in ('class_teacher', 'other_staff', 'student_user', 'driver'):
        assert world[who].get(url).status_code == 403
        assert world[who].post(url, body, format='json').status_code == 403
    assert world['admin'].delete(f'{url}?id={vid}').status_code == 204
    assert VaccinationRecord.objects.count() == 0


def test_vaccination_validation(world):
    url = f"/health/students/{world['student'].id}/vaccinations/"
    a = world['admin']
    assert a.post(url, {'vaccine_name': 'X'}, format='json').status_code == 400
    assert a.post(url, {'vaccine_name': 'X', 'date_given': '2999-01-01'}, format='json').status_code == 400
    assert a.post(url, {'vaccine_name': '<b>X</b>', 'dose_number': 0, 'due_date': '2030-01-01'},
                  format='json').status_code == 400
    assert a.delete(f'{url}?id=not-a-uuid').status_code == 404


def test_sickbay_matrix(world):
    sid = world['student'].id
    url = f'/health/students/{sid}/sickbay/'
    body = {'complaint': 'Headache', 'action_taken': 'Rested', 'parent_informed': True}
    assert world['admin'].post(url, body, format='json').status_code == 201
    # teachers who teach the child may record, but not read back
    assert world['class_teacher'].post(url, body, format='json').status_code == 201
    assert world['subject_teacher'].post(url, body, format='json').status_code == 201
    assert world['class_teacher'].get(url).status_code == 403
    assert world['other_staff'].post(url, body, format='json').status_code == 403
    assert world['student_user'].post(url, body, format='json').status_code == 403
    assert world['driver'].post(url, body, format='json').status_code == 403
    assert SickBayVisit.objects.count() == 3
    r = world['parent'].get(url)
    assert r.status_code == 200 and len(r.data) == 3
    assert world['parent'].post(url, body, format='json').status_code == 403
    assert world['admin'].get(url).status_code == 200
    assert world['admin'].post(url, {'complaint': ''}, format='json').status_code == 400


# ---- emergency list -------------------------------------------------------

def test_emergency_list_roles(org_a, make_client, world):
    url = f"/health/classes/{world['section'].id}/emergency-list/"
    assert world['admin'].get(url).status_code == 200
    assert world['class_teacher'].get(url).status_code == 200
    for who in ('subject_teacher', 'other_staff', 'parent', 'student_user', 'driver'):
        assert world[who].get(url).status_code == 403
    other = f"/health/classes/{world['other_section'].id}/emergency-list/"
    assert world['class_teacher'].get(other).status_code == 403


def test_emergency_list_cross_school(org_a, org_b, make_client):
    sec_b = make_section(org_b)
    assert make_client(org_a, 'school_admin').get(
        f'/health/classes/{sec_b.id}/emergency-list/').status_code == 404


def test_emergency_list_content(org_a, make_client, world):
    p2 = make_parent(org_a)
    link(world['student'], p2, primary=False)
    base = f"/health/classes/{world['section'].id}/emergency-list/"
    r = world['admin'].get(base + '?format=json')
    assert r.status_code == 200
    card = r.data['students'][0]
    assert card['allergies'][0]['name'] == 'Peanuts'
    assert card['parent_consent_to_treat'] is True
    assert 'POLICY-INS-777' not in str(r.data) and 'INTERNAL-NOTE-XYZ' not in str(r.data)
    assert 'SecretMed' not in str(r.data)


def test_emergency_list_csv_safe(org_a, make_client, world):
    full_record_obj = StudentHealthRecord.objects.get(student=world['student'])
    full_record_obj.allergies = [{'name': '=HYPERLINK("x")', 'severity': 'severe', 'reaction': '', 'note': ''}]
    full_record_obj.save()
    r = world['admin'].get(f"/health/classes/{world['section'].id}/emergency-list/?format=csv")
    assert r.status_code == 200 and r['Content-Type'].startswith('text/csv')
    text = r.content.decode('utf-8-sig')
    assert "'=HYPERLINK" in text
    assert ',=HYPERLINK' not in text and '"=HYPERLINK' not in text
    cd = r['Content-Disposition']
    assert 'Stu' not in cd and world['student'].admission_number not in cd


def test_safe_cell_unit():
    from health.exports import safe_cell
    for bad in ('=1+1', '+91', '-2', '@sum', '\tx'):
        assert safe_cell(bad).startswith("'")
    assert safe_cell('ok') == 'ok' and safe_cell(None) == ''


def test_emergency_list_pdf(world):
    r = world['class_teacher'].get(f"/health/classes/{world['section'].id}/emergency-list/?format=pdf")
    assert r.status_code == 200 and r.content.startswith(b'%PDF')
    assert 'Stu' not in r['Content-Disposition']
    assert world['admin'].get(
        f"/health/classes/{world['section'].id}/emergency-list/?format=xml").status_code == 400


# ---- trip emergency summary ----------------------------------------------

def _trip(org, student, driver_user=None, status='in_progress'):
    from datetime import date
    from transport.models import Driver, Route, StudentStopAssignment, Trip
    year = student.academic_year
    route = Route.objects.create(organization=org, name='R1', code='R1')
    drv = None
    if driver_user is not None:
        drv = Driver.objects.create(organization=org, first_name='D', last_name='V',
                                    phone=driver_user.username, role='driver')
    trip = Trip.objects.create(route=route, date=date.today(), trip_type='pickup',
                               driver=drv, status=status)
    StudentStopAssignment.objects.create(student=student, academic_year=year, pickup_route=route)
    return trip


def test_trip_summary_driver_own_trip_only(org_a, make_client, world):
    year = world['student'].academic_year
    year.is_current = True
    year.save()
    drv = world['driver']
    trip = _trip(org_a, world['student'], drv.user)
    r = drv.get(f'/health/trip/{trip.id}/emergency-summary/')
    assert r.status_code == 200
    s = r.data['students'][0]
    assert s['allergies'][0]['name'] == 'Peanuts'
    body = str(r.data)
    for secret in SECRETS + ('Asthma', 'Use the epipen'):
        assert secret not in body
    other_driver = make_client(org_a, 'driver')
    assert other_driver.get(f'/health/trip/{trip.id}/emergency-summary/').status_code in (403, 404)
    assert world['admin'].get(f'/health/trip/{trip.id}/emergency-summary/').status_code == 200
    for who in ('parent', 'class_teacher', 'student_user'):
        assert world[who].get(f'/health/trip/{trip.id}/emergency-summary/').status_code == 403


def test_trip_summary_completed_trip_blocked_for_driver(org_a, make_client, world):
    trip = _trip(org_a, world['student'], world['driver'].user, status='completed')
    assert world['driver'].get(f'/health/trip/{trip.id}/emergency-summary/').status_code == 404


def test_trip_summary_cross_school(org_a, org_b, make_client, world):
    st_b = make_student(org_b)
    trip = _trip(org_b, st_b)
    assert make_client(org_a, 'school_admin').get(
        f'/health/trip/{trip.id}/emergency-summary/').status_code == 404
