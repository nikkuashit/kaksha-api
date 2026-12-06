"""Staff homework endpoints: /academics/homework/ (teacher + admin)."""
from datetime import date, timedelta
from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from academics.models import ClassTeacher, Homework, HomeworkSubmission, SubjectTeacher
from notifications.models import Notification
from tests.bugfix.acad_people_helpers import link, make_parent, make_section, make_student, make_subject

H = '/academics/homework/'


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


def _today():
    return timezone.localdate()


def _setup(org, make_client):
    teacher = make_client(org, 'school_staff')
    section = make_section(org)
    subject = make_subject(org)
    SubjectTeacher.objects.create(section=section, subject=subject, teacher=teacher.profile,
                                  academic_year=section.academic_year)
    return teacher, section, subject


def _body(section, subject, **kw):
    d = {'title': 'Ch 5', 'description': 'Do it', 'section': str(section.pk), 'subject': str(subject.pk),
         'due_date': str(_today() + timedelta(days=3))}
    d.update(kw)
    return d


def _hw(section, subject, teacher_profile, **kw):
    return Homework.objects.create(
        section=section, subject=subject, teacher=teacher_profile, academic_year=section.academic_year,
        title=kw.pop('title', 'HW'), description='d', assigned_date=_today(),
        due_date=kw.pop('due_date', _today() + timedelta(days=2)), **kw)


def _results(r):
    assert r.status_code == 200, r.content
    return r.json()['results']


@pytest.mark.django_db
def test_teacher_creates_for_own_section_and_subject(org_a, make_client):
    t, sec, sub = _setup(org_a, make_client)
    r = t.post(H, _body(sec, sub), format='json')
    assert r.status_code == 201, r.content
    j = r.json()
    assert j['status'] == 'open' and j['can_edit'] and j['total_students'] == 0
    assert Homework.objects.get(pk=j['id']).teacher == t.profile


@pytest.mark.django_db
def test_teacher_cannot_create_for_other_section_or_subject(org_a, make_client):
    t, sec, sub = _setup(org_a, make_client)
    other_sec = make_section(org_a)
    other_sub = make_subject(org_a)
    assert t.post(H, _body(other_sec, sub), format='json').status_code == 403
    assert t.post(H, _body(sec, other_sub), format='json').status_code == 403
    # a class teacher may assign any subject to their own section
    ClassTeacher.objects.create(section=other_sec, teacher=t.profile, academic_year=other_sec.academic_year)
    assert t.post(H, _body(other_sec, other_sub), format='json').status_code == 201
    assert Homework.objects.count() == 1


@pytest.mark.django_db
def test_other_teacher_forbidden_and_not_listed(org_a, make_client):
    t, sec, sub = _setup(org_a, make_client)
    hw = _hw(sec, sub, t.profile)
    other = make_client(org_a, 'school_staff')
    assert _results(other.get(H)) == []
    assert other.get(f'{H}{hw.pk}/').status_code == 403
    assert other.patch(f'{H}{hw.pk}/', {'title': 'x'}, format='json').status_code == 403
    assert other.delete(f'{H}{hw.pk}/').status_code == 403
    assert other.get(f'{H}{hw.pk}/submissions/').status_code == 403
    assert other.post(H, _body(sec, sub), format='json').status_code == 403
    assert Homework.objects.filter(pk=hw.pk, title='HW').exists()


@pytest.mark.django_db
@pytest.mark.parametrize('role', ['parent', 'student'])
def test_parent_student_forbidden_everywhere(org_a, make_client, role):
    t, sec, sub = _setup(org_a, make_client)
    hw = _hw(sec, sub, t.profile)
    c = make_client(org_a, role)
    for call in (c.get(H), c.post(H, _body(sec, sub), format='json'), c.get(f'{H}options/'),
                 c.get(f'{H}{hw.pk}/'), c.patch(f'{H}{hw.pk}/', {}, format='json'), c.delete(f'{H}{hw.pk}/'),
                 c.get(f'{H}{hw.pk}/submissions/'),
                 c.post(f'{H}{hw.pk}/submissions/{hw.pk}/grade/', {}, format='json')):
        assert call.status_code == 403


@pytest.mark.django_db
def test_list_filters_and_admin_sees_all(org_a, make_client, django_assert_max_num_queries):
    t, sec, sub = _setup(org_a, make_client)
    sec2, sub2 = make_section(org_a), make_subject(org_a)
    SubjectTeacher.objects.create(section=sec2, subject=sub2, teacher=t.profile, academic_year=sec2.academic_year)
    a = _hw(sec, sub, t.profile, title='Algebra')
    b = _hw(sec2, sub2, t.profile, title='Poem', due_date=_today() - timedelta(days=5))
    admin = make_client(org_a, 'school_admin')
    foreign = _hw(make_section(org_a), make_subject(org_a), None, title='Foreign')
    with django_assert_max_num_queries(12):
        assert {x['id'] for x in _results(t.get(H))} == {str(a.pk), str(b.pk)}
    assert {x['id'] for x in _results(admin.get(H))} == {str(a.pk), str(b.pk), str(foreign.pk)}
    assert [x['id'] for x in _results(t.get(H, {'status': 'open'}))] == [str(a.pk)]
    assert [x['id'] for x in _results(t.get(H, {'status': 'closed'}))] == [str(b.pk)]
    assert [x['id'] for x in _results(t.get(H, {'section': str(sec2.pk)}))] == [str(b.pk)]
    assert [x['id'] for x in _results(t.get(H, {'subject': str(sub.pk)}))] == [str(a.pk)]
    assert [x['id'] for x in _results(t.get(H, {'search': 'alge'}))] == [str(a.pk)]
    assert [x['id'] for x in _results(t.get(H, {'date_from': str(_today())}))] == [str(a.pk)]
    assert [x['id'] for x in _results(t.get(H, {'date_to': str(_today() - timedelta(days=1))}))] == [str(b.pk)]


@pytest.mark.django_db
def test_patch_and_delete_rules(org_a, make_client):
    t, sec, sub = _setup(org_a, make_client)
    admin = make_client(org_a, 'school_admin')
    hw = _hw(sec, sub, t.profile)
    r = t.patch(f'{H}{hw.pk}/', {'title': 'New', 'due_date': str(_today() + timedelta(days=9))}, format='json')
    assert r.status_code == 200 and r.json()['title'] == 'New'
    assert t.patch(f'{H}{hw.pk}/', {'due_date': str(_today() - timedelta(days=9))}, format='json').status_code == 400
    assert admin.patch(f'{H}{hw.pk}/', {'title': 'Admin'}, format='json').status_code == 200
    # no submissions -> hard delete
    assert t.delete(f'{H}{hw.pk}/').status_code == 204
    assert not Homework.objects.filter(pk=hw.pk).exists()
    # submitted work -> archived, hidden, rows kept
    hw2 = _hw(sec, sub, t.profile)
    st = make_student(org_a, sec)
    HomeworkSubmission.objects.create(homework=hw2, student=st, status='submitted', submitted_at=timezone.now())
    r = t.delete(f'{H}{hw2.pk}/')
    assert r.status_code == 200 and r.json()['archived'] is True
    hw2.refresh_from_db()
    assert hw2.is_active is False and hw2.submissions.count() == 1
    assert t.get(f'{H}{hw2.pk}/').status_code == 404
    assert _results(t.get(H)) == []


@pytest.mark.django_db
def test_roster_and_counts(org_a, make_client, django_assert_max_num_queries):
    t, sec, sub = _setup(org_a, make_client)
    hw = _hw(sec, sub, t.profile, due_date=_today() - timedelta(days=1))
    s1, s2, s3 = (make_student(org_a, sec) for _ in range(3))
    outsider = make_student(org_a, make_section(org_a))
    inactive = make_student(org_a, sec)
    type(inactive).all_objects.filter(pk=inactive.pk).update(status='inactive')
    now = timezone.now()
    HomeworkSubmission.objects.create(homework=hw, student=s1, status='submitted', submitted_at=now)
    HomeworkSubmission.objects.create(homework=hw, student=s2, status='late_submission', submitted_at=now,
                                      submission_file=SimpleUploadedFile('a.pdf', b'x'))
    HomeworkSubmission.objects.create(homework=hw, student=outsider, status='submitted', submitted_at=now)
    HomeworkSubmission.objects.create(homework=hw, student=s3, status='in_progress')
    with django_assert_max_num_queries(10):
        r = t.get(f'{H}{hw.pk}/submissions/')
    assert r.status_code == 200, r.content
    j = r.json()
    by = {x['student_id']: x for x in j['students']}
    assert set(by) == {str(s1.pk), str(s2.pk), str(s3.pk)}
    assert by[str(s1.pk)]['status'] == 'submitted'
    assert by[str(s2.pk)]['status'] == 'late' and by[str(s2.pk)]['file_url']
    assert by[str(s3.pk)]['status'] == 'not_submitted' and by[str(s3.pk)]['submitted_at'] is None
    assert j['summary'] == {'total': 3, 'submitted': 1, 'late': 1, 'not_submitted': 1, 'graded': 0,
                            'submitted_total': 2}
    d = t.get(H).json()['results'][0]
    assert (d['submitted_count'], d['total_students'], d['graded_count']) == (2, 3, 0)


@pytest.mark.django_db
def test_grade_permissions_and_validation(org_a, make_client):
    t, sec, sub = _setup(org_a, make_client)
    admin = make_client(org_a, 'school_admin')
    hw = _hw(sec, sub, t.profile)
    s1, s2 = make_student(org_a, sec), make_student(org_a, sec)
    done = HomeworkSubmission.objects.create(homework=hw, student=s1, status='submitted', submitted_at=timezone.now())
    todo = HomeworkSubmission.objects.create(homework=hw, student=s2, status='in_progress')
    url = f'{H}{hw.pk}/submissions/{done.pk}/grade/'
    # another teacher of the same section/subject is not the homework's teacher
    other = make_client(org_a, 'school_staff')
    SubjectTeacher.objects.create(section=sec, subject=make_subject(org_a), teacher=other.profile,
                                  academic_year=sec.academic_year)
    assert other.post(url, {'marks_obtained': 5, 'max_marks': 10}, format='json').status_code == 403
    assert t.post(url, {'marks_obtained': 11, 'max_marks': 10}, format='json').status_code == 400
    assert t.post(url, {'marks_obtained': 5}, format='json').status_code == 400  # no max yet
    assert t.post(f'{H}{hw.pk}/submissions/{todo.pk}/grade/', {'marks_obtained': 1, 'max_marks': 10},
                  format='json').status_code == 400
    r = t.post(url, {'marks_obtained': '8.5', 'max_marks': 10, 'teacher_feedback': 'Good'}, format='json')
    assert r.status_code == 200, r.content
    done.refresh_from_db()
    assert done.marks_obtained == 8.5 and done.graded_by == t.profile and done.graded_at
    # max marks are remembered, admin may regrade
    assert admin.post(url, {'marks_obtained': 9}, format='json').status_code == 200
    roster = t.get(f'{H}{hw.pk}/submissions/').json()
    assert roster['summary']['graded'] == 1
    assert t.get(H).json()['results'][0]['graded_count'] == 1
    assert t.post(f'{H}{hw.pk}/submissions/{done.pk}x/grade/', {}, format='json').status_code == 404


@pytest.mark.django_db
def test_cross_school_isolation(org_a, org_b, make_client):
    t, sec, sub = _setup(org_a, make_client)
    hw = _hw(sec, sub, t.profile)
    st = make_student(org_a, sec)
    s = HomeworkSubmission.objects.create(homework=hw, student=st, status='submitted', submitted_at=timezone.now())
    b_admin = make_client(org_b, 'school_admin')
    b_teacher = make_client(org_b, 'school_staff')
    for c in (b_admin, b_teacher):
        assert _results(c.get(H)) == []
        assert c.get(f'{H}{hw.pk}/').status_code == 404
        assert c.get(f'{H}{hw.pk}/submissions/').status_code == 404
        assert c.patch(f'{H}{hw.pk}/', {'title': 'x'}, format='json').status_code == 404
        assert c.delete(f'{H}{hw.pk}/').status_code == 404
        assert c.post(f'{H}{hw.pk}/submissions/{s.pk}/grade/', {'marks_obtained': 1, 'max_marks': 2},
                      format='json').status_code == 404
    # admin of B cannot create into A's section; header spoofing gets nothing either
    assert b_admin.post(H, _body(sec, sub), format='json').status_code == 400
    spoof = make_client(org_b, 'school_admin', header_org=org_a)
    assert spoof.get(H).status_code == 403
    assert Homework.objects.filter(pk=hw.pk, title='HW').exists()


@pytest.mark.django_db
def test_attachment_validation(org_a, make_client):
    t, sec, sub = _setup(org_a, make_client)

    def post(name, size=10):
        return t.post(H, _body(sec, sub, attachment=SimpleUploadedFile(name, b'x' * size)), format='multipart')
    ok = post('sheet.pdf')
    assert ok.status_code == 201 and ok.json()['attachment_name'].endswith('.pdf') and ok.json()['attachment_url']
    assert post('evil.exe').status_code == 400
    assert post('x.html').status_code == 400
    assert post('big.pdf', 10 * 1024 * 1024 + 1).status_code == 400
    assert Homework.objects.count() == 1
    hid = ok.json()['id']
    r = t.patch(f'{H}{hid}/', {'remove_attachment': True}, format='json')
    assert r.status_code == 200 and r.json()['attachment_url'] is None


@pytest.mark.django_db
def test_notifications_only_for_that_section_and_school(org_a, org_b, make_client):
    t, sec, sub = _setup(org_a, make_client)
    stu = make_client(org_a, 'student')
    s_in = make_student(org_a, sec)
    s_in.user_profile = stu.profile
    s_in.save()
    par = make_client(org_a, 'parent')
    link(s_in, make_parent(org_a, par.profile))
    # same school, other section
    other_stu, other_par = make_client(org_a, 'student'), make_client(org_a, 'parent')
    s_out = make_student(org_a, make_section(org_a))
    s_out.user_profile = other_stu.profile
    s_out.save()
    link(s_out, make_parent(org_a, other_par.profile))
    # other school
    b_stu = make_client(org_b, 'student')
    s_b = make_student(org_b)
    s_b.user_profile = b_stu.profile
    s_b.save()
    with mock.patch('notifications.push.send_push') as push:
        r = t.post(H, _body(sec, sub), format='json')
    assert r.status_code == 201, r.content
    got = set(Notification.objects.filter(event_type='homework_assigned').values_list('user_id', flat=True))
    assert got == {stu.user.id, par.user.id}
    n = Notification.objects.get(user=stu.user, event_type='homework_assigned')
    assert n.title == f'New homework: {sub.name}'
    push.assert_called_once()


@pytest.mark.django_db
def test_notification_failure_never_breaks_request(org_a, make_client):
    t, sec, sub = _setup(org_a, make_client)
    with mock.patch('notifications.push.notify_and_push', side_effect=RuntimeError('boom')):
        assert t.post(H, _body(sec, sub), format='json').status_code == 201
    assert Homework.objects.count() == 1


@pytest.mark.django_db
def test_options_lists_only_what_teacher_teaches(org_a, make_client):
    t, sec, sub = _setup(org_a, make_client)
    make_section(org_a)
    j = t.get(f'{H}options/').json()
    assert [s['id'] for s in j['sections']] == [str(sec.pk)]
    assert j['sections'][0]['subject_ids'] == [str(sub.pk)]
    assert [s['id'] for s in j['subjects']] == [str(sub.pk)]
    admin = make_client(org_a, 'school_admin')
    assert admin.get(f'{H}options/').status_code == 200
