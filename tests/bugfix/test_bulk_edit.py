"""Mass edit of class, house and bus stop for a selection of students: preview, apply, undo."""
from datetime import date, timedelta

import pytest
from django.utils import timezone

from academics.models import Grade, Section, Student, StudentEnrollment
from academics.models_bulk_edit import BulkEditJob
from houses.models import House, StudentHouse
from tenants.models import AuditLog
from tests.bugfix.acad_people_helpers import make_section, make_student, make_year
from transport.models import BusStop, Route, RouteStop, StudentStopAssignment

pytestmark = pytest.mark.django_db
URL = '/academics/bulk-edit/'


def enroll(student):
    return StudentEnrollment.objects.create(
        student=student, grade=student.current_section.grade, section=student.current_section,
        academic_year=student.academic_year, roll_number=student.roll_number, enrolled_date=date(2024, 6, 1),
        status='active', is_current=True)


@pytest.fixture
def school(org_a):
    year = make_year(org_a)
    five = Grade.objects.create(number=5, name='Grade 5', academic_year=year)
    six_grade = Grade.objects.create(number=6, name='Grade 6', academic_year=year)
    a = Section.objects.create(grade=five, name='A', academic_year=year)
    b = Section.objects.create(grade=five, name='B', academic_year=year)
    six = Section.objects.create(grade=six_grade, name='A', academic_year=year)
    kids = [make_student(org_a, a) for _ in range(3)]
    for k in kids:
        enroll(k)
    return {'year': year, 'a': a, 'b': b, 'six': six, 'kids': kids}


def ids(kids):
    return [str(k.id) for k in kids]


def preview(client, kids, **change):
    return client.post(URL + 'preview/', {'student_ids': ids(kids), 'change': change}, format='json')


def apply(client, job_id):
    return client.post(f'{URL}{job_id}/apply/')


def undo(client, job_id):
    return client.post(f'{URL}{job_id}/undo/')


def bus(org, name='Gate'):
    stop = BusStop.all_objects.create(organization=org, name=name, code=name[:3].upper(), latitude='22.7', longitude='82.7')
    route = Route.all_objects.create(organization=org, name=f'R-{name}', code=f'R{name[:2]}')
    RouteStop.objects.create(route=route, bus_stop=stop, sequence=1)
    return route, stop


# ------------------------------------------------------------------ preview writes nothing


def test_preview_describes_every_row_and_changes_nothing(org_a, make_client, school):
    admin = make_client(org_a, 'school_admin')
    r = preview(admin, school['kids'], kind='section', section_id=str(school['b'].id))
    body = r.json()
    assert r.status_code == 201 and body['status'] == 'previewed' and body['can_apply'] is True
    assert body['summary'] == {'total': 3, 'will_change': 3, 'unchanged': 0, 'problems': 0, 'warnings': 0}
    assert body['rows'][0]['from'] == school['a'].full_name and body['rows'][0]['to'] == school['b'].full_name
    assert all(Student.objects.get(pk=k.pk).current_section_id == school['a'].id for k in school['kids'])
    assert not AuditLog.objects.filter(action='bulk_edit_apply').exists()


def test_preview_flags_each_problem_per_row_not_for_the_whole_request(org_a, make_client, school):
    k1, k2, k3 = school['kids']
    Student.all_objects.filter(pk=k2.pk).update(status='inactive')
    Student.all_objects.filter(pk=k3.pk).update(current_section=school['b'])
    admin = make_client(org_a, 'school_admin')
    rows = {r['student_id']: r for r in preview(admin, school['kids'], kind='section', section_id=str(school['b'].id)).json()['rows']}
    assert rows[str(k1.id)]['problem'] is None and rows[str(k1.id)]['skip'] is False
    assert rows[str(k2.id)]['problem'] == 'Not an active student'
    assert rows[str(k3.id)]['skip'] is True and rows[str(k3.id)]['problem'] is None       # already there


def test_another_class_is_refused_per_row_with_the_reason(org_a, make_client, school):
    rows = preview(make_client(org_a, 'school_admin'), school['kids'], kind='section', section_id=str(school['six'].id)).json()['rows']
    assert all('A different class' in r['problem'] for r in rows)


def test_a_roll_number_clash_is_a_warning_not_a_blocker(org_a, make_client, school):
    other = make_student(org_a, school['b'])
    Student.all_objects.filter(pk=other.pk).update(roll_number=school['kids'][0].roll_number)
    body = preview(make_client(org_a, 'school_admin'), school['kids'][:1], kind='section', section_id=str(school['b'].id)).json()
    assert body['summary']['warnings'] == 1 and body['summary']['will_change'] == 1


def test_bad_requests_are_400s(org_a, make_client, school):
    admin = make_client(org_a, 'school_admin')
    assert admin.post(URL + 'preview/', {'student_ids': [], 'change': {'kind': 'section'}}, format='json').status_code == 400
    assert admin.post(URL + 'preview/', {'student_ids': ['nope'], 'change': {'kind': 'house', 'house_id': None}}, format='json').status_code == 400
    assert admin.post(URL + 'preview/', {'student_ids': ids(school['kids'])}, format='json').status_code == 400
    assert preview(admin, school['kids'], kind='nonsense').status_code == 400
    assert preview(admin, school['kids'], kind='section').status_code == 400
    assert preview(admin, school['kids'], kind='section', section_id='not-a-uuid').status_code == 400
    too_many = [str(__import__('uuid').uuid4()) for _ in range(501)]
    assert admin.post(URL + 'preview/', {'student_ids': too_many, 'change': {'kind': 'house', 'house_id': None}}, format='json').status_code == 400


# ------------------------------------------------------------------ apply and undo: section


def test_apply_moves_students_keeps_enrollment_in_sync_and_audits_once(org_a, make_client, school):
    admin = make_client(org_a, 'school_admin')
    job = preview(admin, school['kids'], kind='section', section_id=str(school['b'].id)).json()
    r = apply(admin, job['id'])
    body = r.json()
    assert r.status_code == 200 and body['status'] == 'applied' and body['applied_count'] == 3 and body['can_undo'] is True
    for k in school['kids']:
        assert Student.objects.get(pk=k.pk).current_section_id == school['b'].id
        e = StudentEnrollment.objects.get(student=k, is_current=True)
        assert e.section_id == school['b'].id and 'bulk edit' in e.notes
    assert AuditLog.objects.filter(action='bulk_edit_apply').count() == 1
    assert AuditLog.objects.filter(action='bulk', object_repr__startswith='bulk:bulk edit').count() == 1


def test_apply_twice_is_a_409_and_changes_nothing_more(org_a, make_client, school):
    admin = make_client(org_a, 'school_admin')
    job = preview(admin, school['kids'], kind='section', section_id=str(school['b'].id)).json()
    assert apply(admin, job['id']).status_code == 200
    again = apply(admin, job['id'])
    assert again.status_code == 409 and again.json()['code'] == 'already_applied'


def test_apply_rechecks_rows_because_data_can_change_after_the_preview(org_a, make_client, school):
    k1, k2, _ = school['kids']
    admin = make_client(org_a, 'school_admin')
    job = preview(admin, school['kids'], kind='section', section_id=str(school['b'].id)).json()
    Student.all_objects.filter(pk=k2.pk).update(status='inactive')            # changed after the preview
    body = apply(admin, job['id']).json()
    assert body['applied_count'] == 2 and body['skipped_count'] == 1
    assert Student.objects.get(pk=k2.pk).current_section_id == school['a'].id


def test_an_expired_preview_cannot_be_applied(org_a, make_client, school):
    admin = make_client(org_a, 'school_admin')
    job = preview(admin, school['kids'], kind='section', section_id=str(school['b'].id)).json()
    BulkEditJob.all_objects.filter(pk=job['id']).update(expires_at=timezone.now() - timedelta(minutes=1))
    r = apply(admin, job['id'])
    assert r.status_code == 400 and r.json()['code'] == 'expired'


def test_undo_restores_everything_once(org_a, make_client, school):
    admin = make_client(org_a, 'school_admin')
    job = preview(admin, school['kids'], kind='section', section_id=str(school['b'].id)).json()
    apply(admin, job['id'])
    r = undo(admin, job['id'])
    body = r.json()
    assert r.status_code == 200 and body['status'] == 'undone' and body['restored_count'] == 3 and body['conflicts'] == []
    for k in school['kids']:
        assert Student.objects.get(pk=k.pk).current_section_id == school['a'].id
        assert StudentEnrollment.objects.get(student=k, is_current=True).section_id == school['a'].id
    again = undo(admin, job['id'])
    assert again.status_code == 409 and again.json()['code'] == 'not_undoable'
    assert AuditLog.objects.filter(action='bulk_edit_undo').count() == 1


def test_undo_leaves_a_student_alone_if_someone_changed_them_since(org_a, make_client, school):
    k1, k2, k3 = school['kids']
    admin = make_client(org_a, 'school_admin')
    job = preview(admin, school['kids'], kind='section', section_id=str(school['b'].id)).json()
    apply(admin, job['id'])
    Student.all_objects.filter(pk=k2.pk).update(current_section=school['six'])           # moved again by hand
    body = undo(admin, job['id']).json()
    assert body['restored_count'] == 2 and body['conflict_count'] == 1 and body['conflicts'][0]['student_id'] == str(k2.id)
    assert Student.objects.get(pk=k2.pk).current_section_id == school['six'].id
    assert Student.objects.get(pk=k1.pk).current_section_id == school['a'].id


def test_the_undo_window_closes_after_24_hours(org_a, make_client, school):
    admin = make_client(org_a, 'school_admin')
    job = preview(admin, school['kids'], kind='section', section_id=str(school['b'].id)).json()
    apply(admin, job['id'])
    BulkEditJob.all_objects.filter(pk=job['id']).update(expires_at=timezone.now() - timedelta(minutes=1))
    r = undo(admin, job['id'])
    assert r.status_code == 400 and r.json()['code'] == 'expired'
    assert Student.objects.get(pk=school['kids'][0].pk).current_section_id == school['b'].id


# ------------------------------------------------------------------ house


def test_house_assign_move_remove_and_undo(org_a, make_client, school):
    red = House.all_objects.create(organization=org_a, name='Red')
    blue = House.all_objects.create(organization=org_a, name='Blue')
    k1, k2, k3 = school['kids']
    StudentHouse.all_objects.create(organization=org_a, student=k1, house=blue)
    admin = make_client(org_a, 'school_admin')
    job = preview(admin, school['kids'], kind='house', house_id=str(red.id)).json()
    assert job['rows'][0]['from'] == 'Blue' and job['rows'][1]['from'] == 'No house' and job['rows'][1]['to'] == 'Red'
    assert apply(admin, job['id']).json()['applied_count'] == 3
    assert set(StudentHouse.all_objects.filter(house=red).values_list('student_id', flat=True)) == {k.id for k in school['kids']}
    assert undo(admin, job['id']).json()['restored_count'] == 3
    assert StudentHouse.all_objects.get(student=k1).house_id == blue.id
    assert not StudentHouse.all_objects.filter(student__in=[k2, k3]).exists()


def test_house_can_be_cleared_and_unchanged_rows_are_skipped(org_a, make_client, school):
    red = House.all_objects.create(organization=org_a, name='Red')
    k1, k2, k3 = school['kids']
    StudentHouse.all_objects.create(organization=org_a, student=k1, house=red)
    admin = make_client(org_a, 'school_admin')
    job = preview(admin, school['kids'], kind='house', house_id=None).json()
    assert job['summary']['will_change'] == 1 and job['summary']['unchanged'] == 2
    apply(admin, job['id'])
    assert not StudentHouse.all_objects.exists()
    undo(admin, job['id'])
    assert StudentHouse.all_objects.get(student=k1).house_id == red.id


def test_an_inactive_or_foreign_house_is_refused(org_a, org_b, make_client, school):
    admin = make_client(org_a, 'school_admin')
    foreign = House.all_objects.create(organization=org_b, name='Theirs')
    dead = House.all_objects.create(organization=org_a, name='Old', is_active=False)
    assert preview(admin, school['kids'], kind='house', house_id=str(foreign.id)).status_code == 400
    assert preview(admin, school['kids'], kind='house', house_id=str(dead.id)).status_code == 400


# ------------------------------------------------------------------ bus stop


def test_bus_stop_creates_updates_and_undoes(org_a, make_client, school):
    route, stop = bus(org_a, 'Gate')
    route2, stop2 = bus(org_a, 'Mall')
    k1, k2, k3 = school['kids']
    StudentStopAssignment.objects.create(student=k1, academic_year=k1.academic_year, pickup_stop=stop2, pickup_route=route2)
    admin = make_client(org_a, 'school_admin')
    job = preview(admin, school['kids'], kind='bus_stop', pickup_route=str(route.id), pickup_stop=str(stop.id),
                  drop_route=str(route.id), drop_stop=str(stop.id)).json()
    assert job['rows'][0]['from'].startswith('pickup Mall') and job['rows'][1]['from'] == 'No bus'
    assert apply(admin, job['id']).json()['applied_count'] == 3
    a = StudentStopAssignment.objects.get(student=k1)
    assert a.pickup_stop_id == stop.id and a.drop_stop_id == stop.id and StudentStopAssignment.objects.count() == 3
    assert undo(admin, job['id']).json()['restored_count'] == 3
    back = StudentStopAssignment.objects.get(student=k1)
    assert back.pickup_stop_id == stop2.id and back.drop_stop_id is None
    assert not StudentStopAssignment.objects.filter(student__in=[k2, k3]).exists()


def test_bus_stop_checks_the_stop_is_on_the_route_and_in_this_school(org_a, org_b, make_client, school):
    route, stop = bus(org_a, 'Gate')
    _, other_stop = bus(org_a, 'Mall')
    theirs_route, theirs_stop = bus(org_b, 'Far')
    admin = make_client(org_a, 'school_admin')
    assert preview(admin, school['kids'], kind='bus_stop', pickup_route=str(route.id), pickup_stop=str(other_stop.id)).status_code == 400
    assert preview(admin, school['kids'], kind='bus_stop', pickup_route=str(theirs_route.id), pickup_stop=str(theirs_stop.id)).status_code == 400
    assert preview(admin, school['kids'], kind='bus_stop').status_code == 400


def test_bus_stop_needs_the_transport_module(org_a, make_client, school, monkeypatch):
    route, stop = bus(org_a, 'Gate')
    monkeypatch.setattr('tenants.features.effective_features', lambda org, *a, **k: {'transport': False})
    r = preview(make_client(org_a, 'school_admin'), school['kids'], kind='bus_stop', pickup_route=str(route.id), pickup_stop=str(stop.id))
    assert r.status_code == 403


# ------------------------------------------------------------------ who and which school


def test_only_a_school_admin_may_use_it(org_a, make_client, school):
    for role in ('school_staff', 'clerk', 'counsellor', 'accountant', 'nurse', 'parent', 'student', 'driver'):
        c = make_client(org_a, role)
        assert preview(c, school['kids'], kind='house', house_id=None).status_code == 403, role
        assert c.get(URL).status_code == 403, role


def test_another_schools_students_and_jobs_are_out_of_reach(org_a, org_b, make_client, school):
    theirs = make_student(org_b, make_section(org_b, year=make_year(org_b), number=5, name='A'))
    admin = make_client(org_a, 'school_admin')
    body = admin.post(URL + 'preview/', {'student_ids': [str(theirs.id)] + ids(school['kids'][:1]),
                                         'change': {'kind': 'section', 'section_id': str(school['b'].id)}}, format='json').json()
    assert body['rows'][0]['problem'] == 'Student not found in this school' and body['rows'][0]['name'] == ''
    assert body['summary']['will_change'] == 1
    job = preview(admin, school['kids'], kind='house', house_id=None).json()
    other = make_client(org_b, 'school_admin')
    assert apply(other, job['id']).status_code == 404
    assert undo(other, job['id']).status_code == 404
    assert make_client(org_b, 'school_admin').get(URL).json()['results'] == []


def test_the_list_shows_applied_and_undone_changes_not_open_previews(org_a, make_client, school):
    admin = make_client(org_a, 'school_admin')
    applied = preview(admin, school['kids'], kind='section', section_id=str(school['b'].id)).json()
    apply(admin, applied['id'])
    preview(admin, school['kids'], kind='house', house_id=None)                         # left as a preview
    rows = admin.get(URL).json()['results']
    assert [r['id'] for r in rows] == [applied['id']] and rows[0]['can_undo'] is True and 'rows' not in rows[0]
