import json

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tenants.models import AuditLog
from tests.bugfix.acad_people_helpers import make_student
from tests.student_leave.conftest import URL, body

pytestmark = pytest.mark.django_db
SECRET_REASON = 'Chickenpox ZZREASONZZ'
SECRET_NOTE = 'Doctor said rest ZZNOTEZZ'


def rows():
    return AuditLog.objects.filter(action__startswith='student_leave_').order_by('created_at')


def test_audit_rows_for_the_whole_life_have_no_pii(school):
    g = school.guardian()
    r = g.client.post(URL, body(school.student, reason=SECRET_REASON), format='json').json()
    school.teacher.post(f"{URL}{r['id']}/approve/", {'note': SECRET_NOTE}, format='json')
    r2 = g.client.post(URL, body(school.student, frm=9, reason=SECRET_REASON), format='json').json()
    school.teacher.post(f"{URL}{r2['id']}/reject/", {'note': SECRET_NOTE}, format='json')
    r3 = g.client.post(URL, body(school.student, frm=15, reason=SECRET_REASON), format='json').json()
    g.client.patch(f"{URL}{r3['id']}/", {'status': 'cancelled'}, format='json')
    school.admin.delete(f"{URL}{r3['id']}/")
    actions = [a.action for a in rows()]
    assert actions == ['student_leave_create', 'student_leave_approve', 'student_leave_create',
                       'student_leave_reject', 'student_leave_create', 'student_leave_cancel',
                       'student_leave_delete']
    blob = json.dumps([[a.object_repr, a.changes, a.model_name] for a in rows()])
    for bad in ('ZZREASONZZ', 'ZZNOTEZZ', 'Aarav', school.student.last_name, g.client.user.username,
                'Chickenpox'):
        assert bad not in blob
    approve = rows()[1]
    assert approve.changes['extra']['status'] == 'approved' and approve.user == school.teacher.profile
    assert approve.changes['extra']['student_id'] == str(school.student.pk)
    assert approve.organization == school.org


def test_failed_decision_writes_no_audit(school):
    req = school.leave(status='approved')
    school.admin.post(f'{URL}{req.pk}/approve/', {}, format='json')
    assert rows().count() == 0


def count_queries(client, url):
    with CaptureQueriesContext(connection) as ctx:
        r = client.get(url)
    assert r.status_code == 200, r.content
    return len(ctx), r.json()


def test_teacher_list_query_count_is_flat(school):
    school.leave()
    q_one, _ = count_queries(school.teacher, URL)
    for i in range(99):
        stu = make_student(school.org, school.section)
        school.leave(student=stu, frm=1 + (i % 5), by=school.admin.user)
    q_many, data = count_queries(school.teacher, URL + '?page_size=100')
    assert data['count'] == 100 and len(data['results']) == 100
    assert q_many <= q_one + 1, (q_one, q_many)


def test_admin_and_parent_list_query_counts_flat(school):
    g = school.guardian()
    school.leave(by=g.client.user)
    a1, _ = count_queries(school.admin, URL)
    p1, _ = count_queries(g.client, URL)
    for i in range(30):
        school.leave(frm=10 + i, by=g.client.user)
    a2, _ = count_queries(school.admin, URL + '?page_size=100')
    p2, _ = count_queries(g.client, URL + '?page_size=100')
    assert a2 <= a1 + 1 and p2 <= p1 + 1, (a1, a2, p1, p2)
