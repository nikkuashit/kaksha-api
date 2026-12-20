"""The year switcher: X-Academic-Year makes a past year read-only and the default year of the year-aware lists."""
from datetime import date

import pytest

from academics.models import AcademicYear, Grade, Section, Student, StudentEnrollment
from academics.serializers import get_current_academic_year
from tests.bugfix.acad_helpers import make_student

pytestmark = pytest.mark.django_db
HDR = 'HTTP_X_ACADEMIC_YEAR'


def years(org):
    old = AcademicYear.all_objects.create(organization=org, name='2024-2025', start_date=date(2024, 6, 1), end_date=date(2025, 5, 31), is_current=False)
    cur = AcademicYear.all_objects.create(organization=org, name='2025-2026', start_date=date(2025, 6, 1), end_date=date(2026, 5, 31), is_current=True)
    return old, cur


def section(year, number, name='A'):
    grade = Grade.objects.create(number=number, name=f'Class {number}', academic_year=year)
    return Section.objects.create(grade=grade, name=name, academic_year=year)


def with_year(client, year):
    client.credentials(**{**client._credentials, HDR: str(year.pk)})
    return client


@pytest.fixture
def world(org_a, make_client):
    old, cur = years(org_a)
    return {'old': old, 'cur': cur, 'old_sec': section(old, 4), 'cur_sec': section(cur, 5), 'admin': make_client(org_a, 'school_admin')}


def edit_year(client, year):
    return client.patch(f'/academics/academic-years/{year.pk}/', {'name': year.name + 'x'}, format='json')


# ------------------------------------------------------------------ read-only

def test_no_header_and_the_current_year_change_nothing(world):
    admin = world['admin']
    assert edit_year(admin, world['cur']).status_code == 200
    assert edit_year(with_year(admin, world['cur']), world['cur']).status_code == 200


def test_a_past_year_refuses_every_write_with_a_clear_code(org_a, world):
    admin = with_year(world['admin'], world['old'])
    r = edit_year(admin, world['old'])
    assert r.status_code == 403 and r.json()['code'] == 'past_year_read_only' and 'closed for changes' in r.json()['detail']
    assert admin.post('/academics/sections/', {'name': 'Z'}, format='json').status_code == 403
    assert admin.delete(f"/academics/sections/{world['old_sec'].id}/").status_code == 403
    assert Section.objects.filter(pk=world['old_sec'].pk).exists()
    assert admin.get(f"/academics/sections/{world['old_sec'].id}/").status_code == 200           # reading is always fine


def test_person_level_writes_stay_open_in_a_past_year(world):
    admin = with_year(world['admin'], world['old'])
    assert admin.put('/accounts/favorites/', {'items': ['fees']}, format='json').status_code == 200
    saved = admin.post('/accounts/saved-views/', {'screen': 'students', 'name': 'v', 'params': {'status': 'active'}}, format='json')
    assert saved.status_code == 201


def test_a_foreign_or_garbage_year_is_ignored_not_an_error(org_a, org_b, world, make_client):
    theirs, _ = years(org_b)
    admin = world['admin']
    with_year(admin, theirs)
    assert edit_year(admin, world['cur']).status_code == 200                       # another school's year: no effect
    admin.credentials(**{**admin._credentials, HDR: 'not-a-uuid'})
    assert edit_year(admin, world['cur']).status_code == 200
    admin.credentials(**{**admin._credentials, HDR: '00000000-0000-0000-0000-000000000000'})
    assert edit_year(admin, world['cur']).status_code == 200


def test_the_rule_applies_to_every_role_not_only_admins(org_a, world, make_client):
    for role in ('school_staff', 'parent'):
        c = with_year(make_client(org_a, role), world['old'])
        assert c.post('/academics/sections/', {}, format='json').status_code == 403, role


# ------------------------------------------------------------------ year-aware lists

def ids(response):
    body = response.json()
    return {r['id'] for r in (body['results'] if isinstance(body, dict) else body)}


def test_lists_default_to_the_chosen_year_and_an_explicit_year_wins(world):
    admin = world['admin']
    assert ids(admin.get('/academics/sections/')) >= {str(world['cur_sec'].id)}
    chosen = with_year(admin, world['old'])
    assert ids(chosen.get('/academics/sections/')) == {str(world['old_sec'].id)}
    assert ids(chosen.get('/academics/sections/', {'academic_year': str(world['cur'].id)})) == {str(world['cur_sec'].id)}
    assert ids(chosen.get('/academics/grades/')) == {str(world['old_sec'].grade_id)}


def test_a_past_years_student_list_uses_enrollment_history_with_that_years_section_and_roll(org_a, world):
    kid = make_student(org_a, world['cur_sec'], roll='9')
    Student.all_objects.filter(pk=kid.pk).update(academic_year=world['cur'])
    StudentEnrollment.objects.create(student=kid, grade=world['old_sec'].grade, section=world['old_sec'], academic_year=world['old'],
                                     roll_number='3', enrolled_date=date(2024, 6, 1), status='promoted', is_current=False)
    StudentEnrollment.objects.create(student=kid, grade=world['cur_sec'].grade, section=world['cur_sec'], academic_year=world['cur'],
                                     roll_number='9', enrolled_date=date(2025, 6, 1), status='active', is_current=True)
    admin = world['admin']
    now = admin.get('/academics/students/').json()['results']
    assert [(r['section_name'], r['roll_number']) for r in now if r['id'] == str(kid.id)] == [(world['cur_sec'].full_name, '9')]
    past = with_year(admin, world['old']).get('/academics/students/').json()
    row = next(r for r in past['results'] if r['id'] == str(kid.id))
    assert row['section_name'] == world['old_sec'].full_name and row['roll_number'] == '3' and past['academic_year_view']['name'] == '2024-2025'
    assert str(kid.id) in ids(admin.get('/academics/students/', {'academic_year': str(world['cur'].id)}))


def test_a_student_who_was_not_enrolled_that_year_is_not_listed(org_a, world):
    newcomer = make_student(org_a, world['cur_sec'])
    Student.all_objects.filter(pk=newcomer.pk).update(academic_year=world['cur'])
    StudentEnrollment.objects.create(student=newcomer, grade=world['cur_sec'].grade, section=world['cur_sec'], academic_year=world['cur'],
                                     roll_number='1', enrolled_date=date(2025, 6, 1), status='active', is_current=True)
    assert str(newcomer.id) not in ids(with_year(world['admin'], world['old']).get('/academics/students/'))


# ------------------------------------------------------------------ small guarantees

def test_the_current_year_the_school_flagged_wins_over_the_date_rule(org_a):
    old, cur = years(org_a)
    assert get_current_academic_year(org_a).pk == cur.pk
    AcademicYear.all_objects.filter(pk=cur.pk).update(is_current=False)
    AcademicYear.all_objects.filter(pk=old.pk).update(is_current=True)
    assert get_current_academic_year(org_a).pk == old.pk


def test_the_browser_may_send_the_header():
    from django.conf import settings
    assert 'x-academic-year' in settings.CORS_ALLOW_HEADERS
