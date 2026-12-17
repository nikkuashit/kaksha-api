"""Approve / reject / cancel, teacher scope, soft delete, pending count, summary, notices."""
import pytest
from django.utils import timezone

from academics.models import ClassTeacher
from notifications.models import Notification
from student_leave.models import StudentLeaveRequest
from tests.bugfix.acad_people_helpers import make_student
from tests.student_leave.conftest import URL, body, today_plus

pytestmark = pytest.mark.django_db


# ---- decisions ----------------------------------------------------------------------------
def test_class_teacher_approves_with_note(school):
    req = school.leave()
    r = school.teacher.post(f'{URL}{req.pk}/approve/', {'note': 'Get well soon'}, format='json')
    assert r.status_code == 200
    j = r.json()
    assert j['status'] == 'approved' and j['decision_note'] == 'Get well soon' and j['decided_at']
    req.refresh_from_db()
    assert req.decided_by == school.teacher.user


def test_reject_without_note_and_note_sanitised(school):
    a, b = school.leave(frm=1), school.leave(frm=5)
    assert school.teacher.post(f'{URL}{a.pk}/reject/', {}, format='json').json()['status'] == 'rejected'
    r = school.teacher.post(f'{URL}{b.pk}/reject/', {'note': '<i>No</i> exams then'}, format='json')
    assert r.json()['decision_note'] == 'No exams then'
    assert school.teacher.post(f'{URL}{b.pk}/reject/', {'note': 'x' * 301}, format='json').status_code == 400


def test_cannot_decide_twice(school):
    req = school.leave()
    assert school.admin.post(f'{URL}{req.pk}/approve/', {}, format='json').status_code == 200
    assert school.admin.post(f'{URL}{req.pk}/reject/', {}, format='json').status_code == 400
    assert school.admin.post(f'{URL}{req.pk}/approve/', {}, format='json').status_code == 400


def test_cannot_decide_cancelled(school):
    req = school.leave(status='cancelled')
    assert school.admin.post(f'{URL}{req.pk}/approve/', {}, format='json').status_code == 400


def test_teacher_only_for_own_section(school):
    other = school.other_teacher()
    req = school.leave()
    assert other.get(f'{URL}{req.pk}/').status_code == 404
    assert other.post(f'{URL}{req.pk}/approve/', {}, format='json').status_code == 404
    assert other.get(URL).json()['count'] == 0
    assert other.get(f'{URL}pending-count/').json() == {'count': 0}
    req.refresh_from_db()
    assert req.status == 'pending'


def test_assistant_class_teacher_via_classteacher_row(school, make_client):
    assistant = make_client(school.org, 'school_staff')
    ClassTeacher.objects.create(section=school.section, teacher=assistant.profile,
                                academic_year=school.section.academic_year, is_primary=False)
    req = school.leave()
    assert assistant.get(URL).json()['count'] == 1
    assert assistant.post(f'{URL}{req.pk}/approve/', {}, format='json').status_code == 200


def test_subject_teacher_without_class_role_sees_nothing(school, make_client):
    nobody = make_client(school.org, 'school_staff')
    school.leave()
    assert nobody.get(URL).json()['count'] == 0


def test_moved_student_follows_new_section(school):
    req = school.leave()
    other = school.other_teacher()
    school.student.current_section = other.section
    school.student.save()
    assert school.teacher.get(f'{URL}{req.pk}/').status_code == 404
    assert other.get(f'{URL}{req.pk}/').status_code == 200


# ---- cancel -------------------------------------------------------------------------------
def test_parent_cancels_pending(school):
    g = school.guardian()
    req = school.leave(frm=-1, to=0)
    r = g.client.patch(f'{URL}{req.pk}/', {'status': 'cancelled'}, format='json')
    assert r.status_code == 200 and r.json()['status'] == 'cancelled' and r.json()['can_cancel'] is False


def test_parent_cancels_approved_only_before_start(school):
    g = school.guardian()
    future = school.leave(frm=3, status='approved')
    started = school.leave(frm=0, to=1, status='approved')
    assert g.client.get(f'{URL}{future.pk}/').json()['can_cancel'] is True
    assert g.client.get(f'{URL}{started.pk}/').json()['can_cancel'] is False
    assert g.client.patch(f'{URL}{future.pk}/', {'status': 'cancelled'}, format='json').status_code == 200
    assert g.client.patch(f'{URL}{started.pk}/', {'status': 'cancelled'}, format='json').status_code == 400


def test_cannot_cancel_rejected_or_cancelled(school):
    g = school.guardian()
    for st in ('rejected', 'cancelled'):
        req = school.leave(frm=3 if st == 'rejected' else 9, status=st)
        assert g.client.patch(f'{URL}{req.pk}/', {'status': 'cancelled'}, format='json').status_code == 400


def test_patch_only_allows_cancel(school):
    g = school.guardian()
    req = school.leave()
    for payload in ({'status': 'approved'}, {'reason': 'x'}, {'status': 'cancelled', 'reason': 'x'}, {}):
        assert g.client.patch(f'{URL}{req.pk}/', payload, format='json').status_code == 400
    req.refresh_from_db()
    assert req.status == 'pending' and req.reason == 'Fever'


def test_cancelled_leave_no_longer_covers(school):
    from student_leave.services import leave_covers
    g = school.guardian()
    req = school.leave(frm=3, status='approved')
    assert leave_covers(school.student, today_plus(3))
    g.client.patch(f'{URL}{req.pk}/', {'status': 'cancelled'}, format='json')
    assert not leave_covers(school.student, today_plus(3))


# ---- soft delete --------------------------------------------------------------------------
def test_admin_delete_is_soft(school):
    req = school.leave()
    assert school.admin.delete(f'{URL}{req.pk}/').status_code == 204
    assert school.admin.get(f'{URL}{req.pk}/').status_code == 404
    assert school.admin.get(URL).json()['count'] == 0
    row = StudentLeaveRequest.all_objects.get(pk=req.pk)
    assert row.deleted_at is not None and row.deleted_by == school.admin.user
    assert StudentLeaveRequest.objects.filter(pk=req.pk).count() == 0
    assert school.admin.delete(f'{URL}{req.pk}/').status_code == 404


def test_deleted_approved_leave_no_longer_covers(school):
    from student_leave.services import leave_covers
    req = school.leave(frm=2, status='approved')
    school.admin.delete(f'{URL}{req.pk}/')
    assert not leave_covers(school.student, today_plus(2))


# ---- pending count + summary --------------------------------------------------------------
def test_pending_count_per_role(school):
    other = make_student(school.org)
    school.leave(frm=1)
    school.leave(frm=5)
    school.leave(frm=9, status='approved')
    school.leave(student=other, frm=1)
    assert school.teacher.get(f'{URL}pending-count/').json() == {'count': 2}
    assert school.admin.get(f'{URL}pending-count/').json() == {'count': 3}


def test_children_summary_upcoming_per_child(school):
    g = school.guardian()
    sib = make_student(school.org, school.section)
    school.guardian(student=sib)
    school.leave(frm=2, to=3, status='approved')
    school.leave(frm=6, status='pending')
    school.leave(frm=-9, to=-8, status='approved')      # past
    school.leave(frm=10, status='rejected')             # not upcoming
    school.leave(student=sib, frm=2)                    # not this parent's child
    data = g.client.get('/student-leave/parent/children-summary/').json()['results']
    assert len(data) == 1
    row = data[0]
    assert row['student_id'] == str(school.student.pk) and row['pending_count'] == 1
    assert [(u['status']) for u in row['upcoming']] == ['approved', 'pending']


def test_children_summary_respects_ended_links(school):
    g = school.guardian(portal=False)
    school.leave(frm=2)
    assert g.client.get('/student-leave/parent/children-summary/').json()['results'] == []


# ---- notices ------------------------------------------------------------------------------
def test_submit_notifies_class_teacher_in_app(school):
    g = school.guardian()
    r = g.client.post(URL, body(school.student), format='json')
    n = Notification.objects.get(user=school.teacher.user, event_type='student_leave_submitted')
    assert n.channel == 'in_app' and 'Aarav' in n.body and str(r.json()['id']) == str(n.related_object_id)
    assert 'Fever' not in n.body and 'Fever' not in n.title


def test_submit_without_class_teacher_still_works(school):
    school.section.class_teacher = None
    school.section.save()
    g = school.guardian()
    assert g.client.post(URL, body(school.student), format='json').status_code == 201
    assert not Notification.objects.filter(event_type='student_leave_submitted').exists()


def test_decision_notifies_guardians_in_app(school):
    g1, g2 = school.guardian(), school.guardian()
    req = school.leave(by=g1.client.user)
    school.teacher.post(f'{URL}{req.pk}/approve/', {'note': 'Private note'}, format='json')
    got = Notification.objects.filter(event_type='student_leave_decided')
    assert {n.user_id for n in got} == {g1.client.user.pk, g2.client.user.pk}
    n = got.first()
    assert n.title == 'Leave approved' and 'Private note' not in n.body and 'Fever' not in n.body
    school.teacher.post(f'{URL}{school.leave(frm=8).pk}/reject/', {}, format='json')
    assert Notification.objects.filter(event_type='student_leave_decided', title='Leave rejected').count() == 2


def test_notice_failure_never_breaks_the_request(school, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('push down')
    monkeypatch.setattr('notifications.push.send_push', boom)
    g = school.guardian()
    r = g.client.post(URL, body(school.student), format='json')
    assert r.status_code == 201
    assert school.teacher.post(f"{URL}{r.json()['id']}/approve/", {}, format='json').status_code == 200


def test_detail_shows_decision_for_parent(school):
    g = school.guardian()
    req = school.leave(frm=2)
    school.teacher.post(f'{URL}{req.pk}/reject/', {'note': 'Exam that day'}, format='json')
    j = g.client.get(f'{URL}{req.pk}/').json()
    assert j['status'] == 'rejected' and j['decision_note'] == 'Exam that day' and j['decided_at']
    assert j['student_name'] == 'Aarav ' + school.student.last_name
    assert j['section_name']
