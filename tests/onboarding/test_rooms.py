import pytest

from academics.models import Desk, RoomLayout, SeatingAssignment
from tests.bugfix.acad_people_helpers import make_section, make_student
from .ds_helpers import issues, run


@pytest.fixture
def admin(org_a, make_client):
    return make_client(org_a, 'school_admin')


def room(org, name='Room 1'):
    return RoomLayout.all_objects.get(organization=org, name=name)


def test_create_room_with_desks(admin, org_a):
    r, done = run(admin, {'rooms': [{'name': 'Room 1', 'rows': 3, 'columns': 4, 'seats_per_desk': 3, 'description': 'Ground floor'}]})
    assert r.data['datasets']['rooms']['create'] == 1
    layout = room(org_a)
    assert (layout.rows, layout.columns, layout.description, layout.is_active) == (3, 4, 'Ground floor', True)
    assert layout.desk_count == 12 and layout.total_seats == 36
    assert done.data['commit']['summary']['rooms']['created'] == 1


def test_default_seats_two_and_required_grid(admin, org_a):
    r, _ = run(admin, {'rooms': [{'name': 'A', 'rows': 2, 'columns': 2}, {'name': 'B'}]}, valid_only=True)
    assert room(org_a, 'A').total_seats == 8
    errs = {e['column'] for i in issues(r, 'rooms') for e in i['errors']}
    assert errs == {'rows', 'columns'}
    assert not RoomLayout.all_objects.filter(organization=org_a, name='B').exists()


def test_limits_are_plain_errors(admin):
    r, _ = run(admin, {'rooms': [{'name': 'X', 'rows': 0, 'columns': 4}, {'name': 'Y', 'rows': 2, 'columns': 99},
                                 {'name': 'Z', 'rows': 2, 'columns': 2, 'seats_per_desk': 4}]}, commit=False)
    assert r.data['datasets']['rooms']['errors'] == 3


def test_idempotent_update_and_unchanged(admin, org_a):
    data = {'rooms': [{'name': 'Room 1', 'rows': 2, 'columns': 2, 'seats_per_desk': 2}]}
    run(admin, data)
    r, _ = run(admin, data, commit=False)
    assert r.data['datasets']['rooms']['unchanged'] == 1
    # grow the grid and change seats, case-insensitive name
    r, _ = run(admin, {'rooms': [{'name': 'room 1', 'rows': 3, 'columns': 3, 'seats_per_desk': 3, 'description': 'n'}]})
    assert r.data['datasets']['rooms']['update'] == 1
    layout = room(org_a)
    assert layout.desk_count == 9 and layout.total_seats == 27 and layout.description == 'n'
    assert RoomLayout.all_objects.filter(organization=org_a).count() == 1
    # shrink: desks outside the grid go away (nobody is seated)
    run(admin, {'rooms': [{'name': 'Room 1', 'rows': 1, 'columns': 2}]})
    assert room(org_a).desk_count == 2 and Desk.objects.filter(room_layout=room(org_a), row__gte=1).count() == 0
    # blank cells keep values
    run(admin, {'rooms': [{'name': 'Room 1'}]})
    layout = room(org_a)
    assert (layout.rows, layout.columns, layout.description) == (1, 2, 'n')


def test_aisle_desks_are_kept(admin, org_a):
    run(admin, {'rooms': [{'name': 'Room 1', 'rows': 2, 'columns': 2}]})
    Desk.objects.filter(room_layout=room(org_a), row=0, column=1).update(is_active=False)
    r, _ = run(admin, {'rooms': [{'name': 'Room 1', 'rows': 2, 'columns': 2, 'seats_per_desk': 2}]}, commit=False)
    assert r.data['datasets']['rooms']['unchanged'] == 1


def test_structure_not_changed_when_students_are_seated(admin, org_a):
    run(admin, {'rooms': [{'name': 'Room 1', 'rows': 2, 'columns': 2}]})
    layout = room(org_a)
    section = make_section(org_a)
    student = make_student(org_a, section)
    SeatingAssignment.objects.create(section=section, desk=layout.desks.first(), student=student, position=1)
    r, _ = run(admin, {'rooms': [{'name': 'Room 1', 'rows': 5, 'columns': 5, 'seats_per_desk': 3, 'description': 'new note'}]},
               commit=False)
    assert r.data['datasets']['rooms']['errors'] == 0 and r.data['datasets']['rooms']['warnings'] == 1
    assert 'seated' in issues(r)[0]['warnings'][0]['message']
    run(admin, {'rooms': [{'name': 'Room 1', 'rows': 5, 'columns': 5, 'seats_per_desk': 3, 'description': 'new note'}]})
    layout = room(org_a)
    assert (layout.rows, layout.columns, layout.desk_count, layout.total_seats) == (2, 2, 4, 8)
    assert layout.description == 'new note'
    assert SeatingAssignment.objects.count() == 1


def test_duplicate_room_in_sheet_and_bad_row_does_not_block(admin, org_a):
    r, _ = run(admin, {'rooms': [{'name': 'A', 'rows': 1, 'columns': 1}, {'name': 'a', 'rows': 2, 'columns': 2},
                                 {'name': 'C', 'rows': 1, 'columns': 1}]}, valid_only=True)
    assert 'Duplicate of row 2' in issues(r)[0]['errors'][0]['message']
    assert RoomLayout.all_objects.filter(organization=org_a).count() == 2


def test_tenant_isolation(admin, org_a, org_b, make_client):
    run(make_client(org_b, 'school_admin'), {'rooms': [{'name': 'Room 1', 'rows': 4, 'columns': 4}]})
    run(admin, {'rooms': [{'name': 'Room 1', 'rows': 1, 'columns': 1}]})
    assert room(org_b).desk_count == 16 and room(org_a).desk_count == 1


def test_classes_reference_room_in_same_workbook(admin, org_a):
    from academics.models import Section
    r, _ = run(admin, {
        'academic_year': [{'name': '2025-26', 'start_date': '2025-04-01', 'end_date': '2026-03-31', 'is_current': 'Yes'}],
        'rooms': [{'name': 'Room 9', 'rows': 2, 'columns': 2}],
        'classes_sections': [{'grade': 'Class 5', 'section': 'A', 'room_layout': 'Room 9'},
                             {'grade': 'Class 5', 'section': 'B', 'room_layout': 'Nope'}]})
    assert r.data['datasets']['classes_sections']['errors'] == 0
    assert r.data['datasets']['classes_sections']['warnings'] == 1     # only the unknown room
    assert Section.objects.get(name='A', academic_year__organization=org_a).room_layout == room(org_a, 'Room 9')
    assert Section.objects.get(name='B', academic_year__organization=org_a).room_layout is None
    # re-upload: everything unchanged, including the room reference that now lives in the database
    r2, _ = run(admin, {'rooms': [{'name': 'Room 9', 'rows': 2, 'columns': 2}],
                        'classes_sections': [{'grade': 'Class 5', 'section': 'A', 'room_layout': 'Room 9'}]}, commit=False)
    assert r2.data['datasets']['classes_sections']['unchanged'] == 1 and r2.data['datasets']['rooms']['unchanged'] == 1


def test_rooms_sheet_comes_before_classes(admin):
    from onboarding import registry
    order = [d.key for d in registry.all_datasets()]
    assert order.index('rooms') < order.index('classes_sections')


def test_room_row_failure_means_class_room_is_ignored_not_crash(admin, org_a):
    from academics.models import Section
    r, _ = run(admin, {
        'academic_year': [{'name': '2025-26', 'start_date': '2025-04-01', 'end_date': '2026-03-31', 'is_current': 'Yes'}],
        'rooms': [{'name': 'Bad', 'rows': 1}],
        'classes_sections': [{'grade': 'Class 5', 'section': 'A', 'room_layout': 'Bad'}]}, valid_only=True)
    assert Section.objects.filter(academic_year__organization=org_a, name='A').exists()
    assert not RoomLayout.all_objects.filter(organization=org_a).exists()


@pytest.mark.parametrize('role', ['school_staff', 'parent', 'clerk'])
def test_non_admin_cannot_upload_rooms(org_a, make_client, role):
    from .helpers import BASE
    assert make_client(org_a, role).post(BASE + 'runs/', {}, format='multipart').status_code == 403
