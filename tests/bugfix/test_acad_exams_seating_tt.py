"""Seating / room layouts (API-ACAD-SEAT) and timetable (API-ACAD-TT / API-TT)."""
from datetime import date, time

import pytest

from academics.models import RoomLayout, SeatingAssignment
from hr.models import EmployeeProfile
from timetable.models import Period, TimetableEntry, TimetableTemplate
from tests.bugfix.acad_helpers import (
    make_layout, make_section, make_student, make_subject, make_year, make_grade,
)

pytestmark = pytest.mark.django_db


def _seated_class(org, students=2):
    layout, desks = make_layout(org, rows=2, columns=2)
    section = make_section(org, layout=layout)
    studs = [make_student(org, section, roll=str(i)) for i in range(students)]
    return section, layout, desks, studs


# ------------------------------------------------------------------ layouts
def test_SEAT_F10_layout_perms_and_cross_tenant(org_a, org_b, make_client):
    make_layout(org_b)
    body = {'name': 'R', 'rows': 1, 'columns': 1}
    assert make_client(org_a, 'student').post('/academics/room-layouts/', body, format='json').status_code == 403
    assert make_client(org_a, 'school_admin', header_org=org_b).get('/academics/room-layouts/').status_code == 403
    assert make_client(org_a, 'student').get('/academics/room-layouts/').data['count'] == 0
    r = make_client(org_a, 'school_admin').post('/academics/room-layouts/', body, format='json')
    assert r.status_code == 201
    assert RoomLayout.all_objects.get(id=r.data['id']).organization_id == org_a.id


def test_SEAT_F09_duplicate_keeps_org(org_a, make_client):
    layout, _ = make_layout(org_a)
    c = make_client(org_a, 'school_admin')
    r = c.post(f'/academics/room-layouts/{layout.id}/duplicate/')
    assert r.status_code == 201
    assert RoomLayout.all_objects.get(id=r.data['id']).organization_id == org_a.id
    assert c.get('/academics/room-layouts/').data['count'] == 2


def test_SEAT_F05_desks_data_validated(org_a, make_client):
    c = make_client(org_a, 'school_admin')
    base = {'name': 'R', 'rows': 2, 'columns': 2}
    for bad in ([{'row': 0, 'column': 0, 'capacity': 5}],
                [{'row': 0, 'column': 0}, {'row': 0, 'column': 0}],
                [{'row': 5, 'column': 0}],
                [{'row': 'a', 'column': 0}]):
        assert c.post('/academics/room-layouts/', {**base, 'desks_data': bad}, format='json').status_code == 400
    ok = c.post('/academics/room-layouts/', {**base, 'desks_data': [{'row': 0, 'column': 1, 'capacity': 3}]},
                format='json')
    assert ok.status_code == 201


# ------------------------------------------------------------------ assignments
def test_SEAT_anonymous_and_unscoped_access_closed(org_a, org_b, anon_client, make_client):
    section_b, layout_b, desks_b, studs_b = _seated_class(org_b)
    SeatingAssignment.objects.create(section=section_b, desk=desks_b[0], student=studs_b[0], position=1)
    assert anon_client.get('/academics/seating-assignments/').status_code in (401, 403)
    assert anon_client.post('/academics/seating-assignments/', {}, format='json').status_code in (401, 403)
    assert make_client(org_a, 'student').get('/academics/seating-assignments/').data['count'] == 0
    assert make_client(org_a, 'school_staff').get(
        f'/academics/seating-assignments/?section={section_b.id}').data['count'] == 0
    assert make_client(org_a, 'school_staff', header_org=org_b).get(
        '/academics/seating-assignments/').status_code == 403


def test_SEAT_F24_students_cannot_write(org_a, make_client):
    section, layout, desks, studs = _seated_class(org_a)
    c = make_client(org_a, 'student')
    assert c.post('/academics/seating-assignments/auto-assign/', {'section_id': str(section.id)},
                  format='json').status_code == 403
    assert c.post('/academics/seating-assignments/assign/', {
        'section_id': str(section.id), 'student_id': str(studs[0].id), 'desk_id': str(desks[0].id),
        'position': 1}, format='json').status_code == 403
    assert c.post('/academics/seating-assignments/', {
        'section': str(section.id), 'student': str(studs[0].id), 'desk': str(desks[0].id), 'position': 1},
        format='json').status_code == 403


def test_SEAT_F25_cross_tenant_actions(org_a, org_b, make_client):
    section_b, layout_b, desks_b, studs_b = _seated_class(org_b)
    a1 = SeatingAssignment.objects.create(section=section_b, desk=desks_b[0], student=studs_b[0], position=1)
    a2 = SeatingAssignment.objects.create(section=section_b, desk=desks_b[1], student=studs_b[1], position=1)
    c = make_client(org_a, 'school_staff')
    sid = str(section_b.id)
    assert c.post('/academics/seating-assignments/auto-assign/', {'section_id': sid}, format='json').status_code == 404
    assert c.post('/academics/seating-assignments/clear/', {'section_id': sid}, format='json').status_code == 404
    assert c.post('/academics/seating-assignments/swap/', {
        'assignment_id_1': str(a1.id), 'assignment_id_2': str(a2.id)}, format='json').status_code == 404
    assert c.post('/academics/seating-assignments/unassign/', {'assignment_id': str(a1.id)},
                  format='json').status_code == 404
    assert c.post('/academics/seating-assignments/assign/', {
        'section_id': sid, 'student_id': str(studs_b[0].id), 'desk_id': str(desks_b[2].id), 'position': 1},
        format='json').status_code == 404
    assert SeatingAssignment.objects.count() == 2


def test_SEAT_F25_plain_create_with_foreign_rows_rejected(org_a, org_b, make_client):
    section, layout, desks, studs = _seated_class(org_a)
    _, _, desks_b, studs_b = _seated_class(org_b)
    r = make_client(org_a, 'school_staff').post('/academics/seating-assignments/', {
        'section': str(section.id), 'student': str(studs_b[0].id), 'desk': str(desks[0].id), 'position': 1},
        format='json')
    assert r.status_code == 400


def test_SEAT_F18_F20_F21_F22_assign_validation(org_a, make_client):
    section, layout, desks, studs = _seated_class(org_a)
    other_layout, other_desks = make_layout(org_a)
    other_section_student = make_student(org_a, make_section(org_a), roll='9')
    c = make_client(org_a, 'school_staff')

    def assign(student, desk, position=1):
        return c.post('/academics/seating-assignments/assign/', {
            'section_id': str(section.id), 'student_id': str(student.id), 'desk_id': str(desk.id),
            'position': position}, format='json')

    assert assign(studs[0], other_desks[0]).status_code == 400            # desk of another layout
    assert assign(other_section_student, desks[0]).status_code == 400     # student of another section
    assert assign(studs[0], desks[0], 'a').status_code == 400             # non-integer position
    assert assign(studs[0], desks[0], 1).status_code == 201


def test_SEAT_F22_move_non_int_position(org_a, make_client):
    section, layout, desks, studs = _seated_class(org_a)
    a = SeatingAssignment.objects.create(section=section, desk=desks[0], student=studs[0], position=1)
    r = make_client(org_a, 'school_staff').post('/academics/seating-assignments/move/', {
        'assignment_id': str(a.id), 'desk_id': str(desks[1].id), 'position': 'x'}, format='json')
    assert r.status_code == 400


def test_SEAT_auto_assign_still_works(org_a, make_client):
    section, layout, desks, studs = _seated_class(org_a, students=3)
    r = make_client(org_a, 'school_staff').post('/academics/seating-assignments/auto-assign/',
                                                {'section_id': str(section.id)}, format='json')
    assert r.status_code == 200 and r.data['assigned_count'] == 3


# ------------------------------------------------------------------ timetable
def _period(org, name='P1', start=time(9), end=time(10)):
    return Period.all_objects.create(organization=org, name=name, start_time=start, end_time=end)


def _template(org):
    year = make_year(org)
    t = TimetableTemplate.objects.create(name='T', academic_year=year, is_default=True)
    return t, year


def test_TT_F01_students_cannot_write_admin_can(org_a, make_client):
    body = {'name': 'P1', 'start_time': '09:00', 'end_time': '10:00'}
    for role in ('student', 'parent', 'school_staff'):
        assert make_client(org_a, role).post('/timetable/periods/', body, format='json').status_code == 403
    admin = make_client(org_a, 'school_admin')
    r = admin.post('/timetable/periods/', body, format='json')
    assert r.status_code == 201, r.content
    assert Period.all_objects.get(id=r.data['id']).organization_id == org_a.id
    pid = r.data['id']
    assert make_client(org_a, 'student').delete(f'/timetable/periods/{pid}/').status_code == 403
    assert make_client(org_a, 'student').get('/timetable/periods/').status_code == 200


def test_TT_F01_templates_entries_substitutions_writes_blocked(org_a, make_client):
    template, year = _template(org_a)
    section = make_section(org_a, make_grade(org_a, year))
    period = _period(org_a)
    subject = make_subject(org_a)
    student = make_client(org_a, 'student')
    assert student.post('/timetable/templates/', {'name': 'x', 'academic_year': str(year.id)},
                        format='json').status_code == 403
    assert student.post(f'/timetable/templates/{template.id}/set_default/').status_code == 403
    entry_body = {'template': str(template.id), 'section': str(section.id), 'subject': str(subject.id),
                  'period': str(period.id), 'day_of_week': 0}
    assert student.post('/timetable/entries/', entry_body, format='json').status_code == 403
    assert student.post('/timetable/entries/bulk_create/', {'entries': [entry_body]}, format='json').status_code == 403
    assert student.post('/timetable/substitutions/', {}, format='json').status_code == 403
    assert make_client(org_a, 'school_admin').post('/timetable/entries/', entry_body, format='json').status_code == 201


def test_TT_F02_scoped_per_school(org_a, org_b, make_client):
    template_b, year_b = _template(org_b)
    section_b = make_section(org_b, make_grade(org_b, year_b))
    period_b = _period(org_b)
    entry_b = TimetableEntry.objects.create(template=template_b, section=section_b, subject=make_subject(org_b),
                                            period=period_b, day_of_week=1)
    _period(org_a, 'mine')
    a = make_client(org_a, 'school_admin')
    assert [p['name'] for p in a.get('/timetable/periods/').data['results']] == ['mine']
    assert a.get('/timetable/templates/').data['count'] == 0
    assert a.get('/timetable/entries/').data['count'] == 0
    assert a.get(f'/timetable/entries/{entry_b.id}/').status_code == 404
    assert a.delete(f'/timetable/entries/{entry_b.id}/').status_code == 404
    assert a.get(f'/timetable/entries/section_timetable/?section={section_b.id}').status_code == 404
    assert make_client(org_a, 'school_admin', header_org=org_b).get('/timetable/periods/').status_code == 403


def test_TT_cross_school_references_rejected(org_a, org_b, make_client):
    template_a, year_a = _template(org_a)
    section_a = make_section(org_a, make_grade(org_a, year_a))
    r = make_client(org_a, 'school_admin').post('/timetable/entries/', {
        'template': str(template_a.id), 'section': str(section_a.id), 'subject': str(make_subject(org_b).id),
        'period': str(_period(org_b).id), 'day_of_week': 0}, format='json')
    assert r.status_code == 400
    r = make_client(org_a, 'school_admin').post('/timetable/templates/', {
        'name': 'x', 'academic_year': str(make_year(org_b).id)}, format='json')
    assert r.status_code == 400


def test_TT_F03_filters_applied(org_a, make_client):
    template, year = _template(org_a)
    s1 = make_section(org_a, make_grade(org_a, year), name='A')
    s2 = make_section(org_a, s1.grade, name='B')
    period = _period(org_a)
    subject = make_subject(org_a)
    for sec in (s1, s2):
        TimetableEntry.objects.create(template=template, section=sec, subject=subject, period=period,
                                      day_of_week=0)
    c = make_client(org_a, 'school_staff')
    assert c.get('/timetable/entries/').data['count'] == 2
    assert c.get(f'/timetable/entries/?section={s1.id}').data['count'] == 1
    assert c.get('/timetable/entries/?section=not-a-uuid').data['count'] == 0
    _period(org_a, 'off')
    Period.all_objects.filter(name='off').update(is_active=False)
    assert c.get('/timetable/periods/?is_active=false').data['count'] == 1
    assert c.get('/timetable/periods/?is_active=true').data['count'] == 1


def test_TT_F10_bulk_create_is_atomic(org_a, make_client):
    template, year = _template(org_a)
    section = make_section(org_a, make_grade(org_a, year))
    p1, p2 = _period(org_a, 'P1'), _period(org_a, 'P2', time(10), time(11))
    subject = make_subject(org_a)
    TimetableEntry.objects.create(template=template, section=section, subject=subject, period=p2, day_of_week=0)
    base = {'template': str(template.id), 'section': str(section.id), 'subject': str(subject.id), 'day_of_week': 0}
    r = make_client(org_a, 'school_admin').post('/timetable/entries/bulk_create/', {'entries': [
        {**base, 'period': str(p1.id)}, {**base, 'period': str(p1.id)}]}, format='json')
    assert r.status_code == 400   # duplicate inside the batch -> DB conflict -> rolled back
    assert TimetableEntry.objects.count() == 1
    r = make_client(org_a, 'school_admin').post('/timetable/entries/bulk_create/', {'entries': [
        {**base, 'period': str(p1.id)}]}, format='json')
    assert r.status_code == 201 and TimetableEntry.objects.count() == 2


def test_TT_F04_period_start_before_end(org_a, make_client):
    r = make_client(org_a, 'school_admin').post(
        '/timetable/periods/', {'name': 'bad', 'start_time': '10:00', 'end_time': '09:00'}, format='json')
    assert r.status_code == 400


def test_TT_section_timetable_bad_params(org_a, make_client):
    template, year = _template(org_a)
    section = make_section(org_a, make_grade(org_a, year))
    c = make_client(org_a, 'school_staff')
    assert c.get('/timetable/entries/section_timetable/').status_code == 400
    assert c.get(f'/timetable/entries/section_timetable/?section={section.id}&day_of_week=x').status_code == 400
    assert c.get('/timetable/entries/section_timetable/?section=zzz').status_code == 404
