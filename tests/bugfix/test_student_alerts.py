"""Student alerts: custom alerts CRUD and the combined, role-filtered alert list."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from academics.models import ClassTeacher, StudentAlert, SubjectTeacher
from .acad_people_helpers import *  # noqa
from .money_helpers import make_fee

pytest.importorskip('fees')


def A(student):
    return f'/academics/students/{student.id}/alerts/'


def C(student):
    return f'/academics/students/{student.id}/custom-alerts/'


def types(r):
    assert r.status_code == 200, r.content
    return sorted(a['type'] for a in r.data['results'])


@pytest.fixture
def world(org_a, make_client):
    section = make_section(org_a)
    stu = make_student(org_a, section)
    cls_teacher = make_client(org_a, 'school_staff')
    section.class_teacher = cls_teacher.profile
    section.save()
    sub_teacher = make_client(org_a, 'school_staff')
    SubjectTeacher.objects.create(section=section, subject=make_subject(org_a), teacher=sub_teacher.profile,
                                  academic_year=section.academic_year)
    other_teacher = make_client(org_a, 'school_staff')
    return dict(org=org_a, stu=stu, admin=make_client(org_a, 'school_admin'), cls=cls_teacher,
                sub=sub_teacher, other=other_teacher, section=section)


def overdue_fee(stu, org):
    fee = make_fee(org, student=stu, amount='500.00')
    fee.due_date = timezone.localdate() - timedelta(days=3)
    fee.save()
    return fee


def medical(stu, org):
    pytest.importorskip('health.services')
    from health.models import StudentHealthRecord
    return StudentHealthRecord.objects.create(
        organization=org, student=stu,
        allergies=[{'name': 'Peanuts', 'severity': 'severe', 'reaction': 'Anaphylaxis', 'note': ''}],
        conditions=[])


def test_custom_alert_crud_admin_only_writes(world, make_client):
    stu, admin = world['stu'], world['admin']
    r = admin.post(C(stu), {'title': 'Gifted', 'detail': 'IQ programme', 'severity': 'info'}, format='json')
    assert r.status_code == 201, r.content
    aid = r.data['id']
    assert r.data['type'] == 'custom' and r.data['active'] is True
    assert StudentAlert.objects.get(pk=aid).created_by_id == admin.user.id
    assert admin.patch(f'{C(stu)}{aid}/', {'title': 'Gifted+', 'severity': 'warning'}, format='json').data['title'] == 'Gifted+'
    assert world['cls'].get(C(stu)).status_code == 200 and len(world['cls'].get(C(stu)).data) == 1
    assert world['cls'].get(f'{C(stu)}{aid}/').status_code == 200
    # staff cannot write, parents/students see nothing
    assert world['cls'].post(C(stu), {'title': 'x'}, format='json').status_code == 403
    assert world['cls'].patch(f'{C(stu)}{aid}/', {'title': 'x'}, format='json').status_code == 403
    assert world['cls'].delete(f'{C(stu)}{aid}/').status_code == 403
    for role in ('parent', 'student'):
        c = make_client(world['org'], role)
        assert c.get(C(stu)).status_code == 403 and c.get(A(stu)).status_code == 403
    assert admin.post(C(stu), {'title': ''}, format='json').status_code == 400
    assert admin.post(C(stu), {'title': 'x', 'starts_on': '2026-02-02', 'ends_on': '2026-01-01'},
                      format='json').status_code == 400
    assert admin.delete(f'{C(stu)}{aid}/').status_code == 204
    assert not StudentAlert.objects.filter(pk=aid).exists()


def test_combined_list_shape_and_custom_windows(world):
    stu, admin = world['stu'], world['admin']
    today = timezone.localdate()
    admin.post(C(stu), {'title': 'Athlete', 'detail': 'State level'}, format='json')
    admin.post(C(stu), {'title': 'Future', 'starts_on': str(today + timedelta(days=3))}, format='json')
    admin.post(C(stu), {'title': 'Past', 'ends_on': str(today - timedelta(days=3))}, format='json')
    admin.post(C(stu), {'title': 'Off', 'active': False}, format='json')
    r = admin.get(A(stu))
    assert r.status_code == 200
    assert [a['title'] for a in r.data['results']] == ['Athlete']
    a = r.data['results'][0]
    assert {'type', 'severity', 'title', 'summary', 'source'} <= set(a)
    assert a['type'] == 'custom' and a['summary'] == 'State level' and a['source'] == 'custom'


def test_guardian_restriction_alert_and_expiry(world):
    from academics.models import StudentParent
    stu = world['stu']
    par = make_parent(world['org'], first_name='Ravi')
    ln = link(stu, par)
    world['admin'].put(f'/academics/students/{stu.id}/guardians/{par.id}/restriction/',
                       {'note': 'Do not release child'}, format='json')
    for who in ('admin', 'cls', 'other'):                 # gate/office staff need it too
        r = world[who].get(A(stu))
        assert types(r) == ['guardian_restriction']
        a = r.data['results'][0]
        assert a['severity'] == 'critical' and 'Do not release child' in a['summary'] and 'Ravi' in a['title']
    StudentParent.objects.filter(pk=ln.pk).update(restriction_expires_on=timezone.localdate() - timedelta(days=1))
    assert types(world['admin'].get(A(stu))) == []
    StudentParent.objects.filter(pk=ln.pk).update(restriction_expires_on=None, restriction_note='')
    assert types(world['admin'].get(A(stu))) == []


def test_fee_alert_admin_only(world):
    stu = world['stu']
    overdue_fee(stu, world['org'])
    r = world['admin'].get(A(stu))
    assert types(r) == ['fee_due']
    assert 'Rs. 500' in r.data['results'][0]['summary'] and r.data['results'][0]['severity'] == 'warning'
    for who in ('cls', 'sub', 'other'):
        assert types(world[who].get(A(stu))) == []


def test_no_fee_alert_when_nothing_overdue(world):
    stu = world['stu']
    make_fee(world['org'], student=stu)                  # due in the future
    assert types(world['admin'].get(A(stu))) == []


def test_medical_alert_visibility(world):
    stu = world['stu']
    medical(stu, world['org'])
    assert types(world['admin'].get(A(stu))) == ['medical']
    assert types(world['cls'].get(A(stu))) == ['medical']
    assert types(world['sub'].get(A(stu))) == ['medical']
    assert types(world['other'].get(A(stu))) == []       # staff who do not teach the child
    a = world['admin'].get(A(stu)).data['results'][0]
    assert a['severity'] == 'critical' and 'Peanuts' in a['summary'] and a['source'] == 'health'


def test_class_teacher_via_classteacher_model(world, make_client):
    stu = world['stu']
    medical(stu, world['org'])
    t = make_client(world['org'], 'school_staff')
    assert types(t.get(A(stu))) == []
    ClassTeacher.objects.create(section=world['section'], teacher=t.profile, academic_year=world['section'].academic_year)
    assert types(t.get(A(stu))) == ['medical']


def test_missing_optional_apps_are_skipped(world, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, 'health.services', None)     # import raises ImportError
    monkeypatch.setitem(sys.modules, 'conduct.services', None)
    assert types(world['admin'].get(A(world['stu']))) == []


def test_behaviour_alert_when_conduct_app_present(world, monkeypatch):
    import sys
    import types as t
    mod = t.ModuleType('conduct.services')
    mod.behaviour_alert_summary = lambda student: {'summary': '3 incidents this month'}
    monkeypatch.setitem(sys.modules, 'conduct.services', mod)
    assert types(world['admin'].get(A(world['stu']))) == ['behaviour']
    assert types(world['cls'].get(A(world['stu']))) == ['behaviour']
    assert types(world['other'].get(A(world['stu']))) == []


def test_isolation(world, org_b, make_client):
    stu = world['stu']
    world['admin'].post(C(stu), {'title': 'Secret'}, format='json')
    other = make_client(org_b, 'school_admin')
    assert other.get(A(stu)).status_code == 404
    assert other.get(C(stu)).status_code == 404
    assert other.post(C(stu), {'title': 'x'}, format='json').status_code == 404
    aid = StudentAlert.objects.get(student=stu).pk
    assert other.delete(f'{C(stu)}{aid}/').status_code == 404
    # alert addressed through the wrong student
    stu2 = make_student(world['org'])
    assert world['admin'].get(f'{C(stu2)}{aid}/').status_code == 404


def test_alert_list_query_ceiling(world, django_assert_max_num_queries):
    stu = world['stu']
    for i in range(5):
        world['admin'].post(C(stu), {'title': f'a{i}'}, format='json')
    overdue_fee(stu, world['org'])
    with django_assert_max_num_queries(20):
        assert world['admin'].get(A(stu)).status_code == 200
    with django_assert_max_num_queries(20):
        assert world['cls'].get(A(stu)).status_code == 200
