"""Teachers may only touch co-scholastic grades / see categories of students they teach;
admission category (RTE/quota) writes are office-only."""
import pytest

from compliance.models import CoScholasticGrade
from welfare.models import StudentCategory
from .health_helpers import *  # noqa

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(org_a, make_client):
    mine, theirs = make_section(org_a), make_section(org_a)
    return dict(
        mine=mine, theirs=theirs,
        my_kid=make_student(org_a, mine), other_kid=make_student(org_a, theirs),
        teacher=teacher_client(org_a, make_client, class_teacher_for=mine),
        admin=make_client(org_a, 'school_admin'), clerk=make_client(org_a, 'clerk'),
        parent=make_client(org_a, 'parent'),
    )


def bulk(w, kid):
    return {'student': str(kid.id), 'academic_year': str(w['mine'].academic_year_id), 'term': 'T1',
            'entries': [{'area': 'Art', 'grade': 'A'}]}


def test_teacher_co_scholastic_write_scoped(org_a, world):
    w = world
    r = w['teacher'].post('/compliance/co-scholastic/bulk/', bulk(w, w['other_kid']), format='json')
    assert r.status_code == 403
    assert not CoScholasticGrade.all_objects.filter(student=w['other_kid']).exists()
    r = w['teacher'].post('/compliance/co-scholastic/bulk/', bulk(w, w['my_kid']), format='json')
    assert r.status_code == 200
    # admin can write for anyone
    assert w['admin'].post('/compliance/co-scholastic/bulk/', bulk(w, w['other_kid']), format='json').status_code == 200


def test_teacher_co_scholastic_read_scoped(org_a, world):
    w = world
    w['admin'].post('/compliance/co-scholastic/bulk/', bulk(w, w['other_kid']), format='json')
    w['admin'].post('/compliance/co-scholastic/bulk/', bulk(w, w['my_kid']), format='json')
    rows = w['teacher'].get('/compliance/co-scholastic/').json()
    assert {r['student'] for r in rows} == {str(w['my_kid'].id)}
    assert w['teacher'].get(f"/compliance/co-scholastic/?student={w['other_kid'].id}").json() == []
    assert len(w['admin'].get('/compliance/co-scholastic/').json()) == 2


def test_category_writes_office_only(org_a, world):
    w = world
    body = lambda kid: {'student': str(kid.id), 'category': 'sibling'}  # noqa: E731
    for kid in (w['my_kid'], w['other_kid']):
        assert w['teacher'].post('/welfare/student-categories/', body(kid), format='json').status_code == 403
    assert w['parent'].post('/welfare/student-categories/', body(w['my_kid']), format='json').status_code == 403
    assert not StudentCategory.all_objects.exists()
    assert w['clerk'].post('/welfare/student-categories/', body(w['other_kid']), format='json').status_code == 201
    r = w['admin'].post('/welfare/student-categories/', body(w['my_kid']), format='json')
    assert r.status_code == 201
    cat = StudentCategory.all_objects.get(student=w['my_kid'])
    assert w['teacher'].patch(f'/welfare/student-categories/{cat.id}/', {'category': 'rte'}, format='json').status_code == 403
    assert w['teacher'].delete(f'/welfare/student-categories/{cat.id}/').status_code == 403


def test_category_read_teacher_scoped(org_a, world):
    w = world
    for kid in (w['my_kid'], w['other_kid']):
        w['admin'].post('/welfare/student-categories/', {'student': str(kid.id), 'category': 'sibling'}, format='json')
    res = w['teacher'].get('/welfare/student-categories/').json()['results']
    assert [r['student'] for r in res] == [str(w['my_kid'].id)]
    assert len(w['clerk'].get('/welfare/student-categories/').json()['results']) == 2
    assert w['parent'].get('/welfare/student-categories/').status_code == 403
