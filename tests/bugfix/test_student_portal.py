"""The student portal endpoints: a student sees only their own, real, published data."""
import calendar
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from academics.models import (
    AcademicYear, Attendance, Exam, ExamResult, ExamType, Grade, Homework, HomeworkSubmission,
    Section, Student, StudentMark, Subject,
)
from communications.models import Announcement
from timetable.models import Period, TimetableEntry, TimetableTemplate

from .acad_people_helpers import make_student

HOME = '/academics/student-portal/home/'
GRADES = '/academics/student-portal/grades/'
ASSIGN = '/academics/student-portal/assignments/'
ACH = '/academics/student-portal/achievements/'
ALL = [HOME, GRADES, ASSIGN, ACH]


def submit_url(hw):
    return f'{ASSIGN}{hw.id}/submit/'


def today():
    return timezone.localdate()


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)


def make_world(org):
    """A school year covering today, one section, a subject, and an exam type."""
    t = today()
    ay = AcademicYear.all_objects.create(organization=org, name=f'AY-{org.slug}', start_date=t - timedelta(days=200),
                                         end_date=t + timedelta(days=150), is_current=True)
    grade = Grade.objects.create(number=9, name='Class 9', academic_year=ay)
    section = Section.objects.create(grade=grade, name='A', academic_year=ay)
    subject = Subject.all_objects.create(organization=org, name='Maths', code='MATH')
    et = ExamType.objects.create(organization=org, name='Half Yearly', code='HY')
    return ay, section, subject, et


def student_client(org, make_client, section):
    c = make_client(org, 'student')
    c.student = make_student(org, section=section, user_profile=c.profile)
    return c


def add_mark(ay, section, subject, et, student, obtained, published=True, name='HY Maths', status='submitted',
             exam=None, max_marks=100):
    exam = exam or Exam.objects.create(exam_type=et, academic_year=ay, grade=section.grade, section=section,
                                       subject=subject, name=name, max_marks=Decimal(max_marks),
                                       exam_date=today() - timedelta(days=10), is_published=published)
    return exam, StudentMark.objects.create(exam=exam, student=student, marks_obtained=Decimal(obtained),
                                            status=status, submitted_at=timezone.now())


def add_hw(ay, section, subject, title='HW', due=3, **kw):
    return Homework.objects.create(section=section, subject=subject, academic_year=ay, title=title,
                                   description='d', assigned_date=today() - timedelta(days=1),
                                   due_date=today() + timedelta(days=due), **kw)


@pytest.fixture
def world(org_a, make_client):
    ay, section, subject, et = make_world(org_a)
    c = student_client(org_a, make_client, section)
    return type('W', (), dict(org=org_a, ay=ay, section=section, subject=subject, et=et, client=c,
                              student=c.student))


# ---------------------------------------------------------------- access
@pytest.mark.parametrize('url', ALL)
@pytest.mark.parametrize('role', ['parent', 'school_staff', 'school_admin'])
def test_other_roles_are_forbidden(url, role, org_a, make_client):
    assert make_client(org_a, role).get(url).status_code == 403


@pytest.mark.parametrize('url', ALL)
def test_anonymous_is_rejected(url, client):
    assert client.get(url).status_code in (401, 403)


@pytest.mark.parametrize('url', ALL)
def test_student_without_record_gets_404(url, org_a, make_client):
    assert make_client(org_a, 'student').get(url).status_code == 404


def test_other_roles_cannot_submit(org_a, make_client, world):
    hw = add_hw(world.ay, world.section, world.subject)
    assert make_client(org_a, 'parent').post(submit_url(hw), {'submission_text': 'x'}).status_code == 403


# ------------------------------------------------------------------ home
def test_home_empty_state_has_no_invented_data(world, django_assert_max_num_queries):
    with django_assert_max_num_queries(19):
        r = world.client.get(HOME)
    assert r.status_code == 200
    d = r.data
    assert d['today'] == today()
    assert d['student']['name'] == f'{world.student.first_name} {world.student.last_name}'
    assert d['timetable_today'] == [] and d['latest_results'] == [] and d['announcements'] == []
    assert d['next_exam'] is None
    assert d['homework'] == {'pending_count': 0, 'overdue_count': 0, 'next_due': []}
    assert d['attendance']['this_month']['percentage'] is None
    assert d['attendance']['last_5_days'] == []
    assert 'fee' not in str(d.keys()).lower()


def test_home_content(world, org_a, django_assert_max_num_queries):
    t = today()
    # timetable
    tpl = TimetableTemplate.objects.create(name='T', academic_year=world.ay, is_default=True)
    p = Period.all_objects.create(organization=org_a, name='Period 1', start_time='09:00', end_time='09:45')
    tpl.periods.add(p)
    TimetableEntry.objects.create(template=tpl, section=world.section, subject=world.subject, period=p,
                                  day_of_week=t.weekday(), room='R1')
    other_day = (t.weekday() + 1) % 7
    TimetableEntry.objects.create(template=tpl, section=world.section, subject=world.subject,
                                  period=Period.all_objects.create(organization=org_a, name='P2', start_time='10:00',
                                                                   end_time='10:45'),
                                  day_of_week=other_day)
    # attendance: last 3 days present/absent/late
    for i, st in enumerate(['present', 'absent', 'late']):
        Attendance.objects.create(student=world.student, section=world.section, academic_year=world.ay,
                                  date=t - timedelta(days=i), status=st)
    # homework: 2 pending (one overdue), 1 submitted
    h1 = add_hw(world.ay, world.section, world.subject, 'Soon', due=1)
    add_hw(world.ay, world.section, world.subject, 'Later', due=5)
    add_hw(world.ay, world.section, world.subject, 'Missed', due=-2)
    h4 = add_hw(world.ay, world.section, world.subject, 'Done', due=2)
    HomeworkSubmission.objects.create(homework=h4, student=world.student, status='submitted',
                                      submitted_at=timezone.now())
    # results: 4 published, only latest 3 returned; one unpublished never shows
    for i in range(4):
        sub = Subject.all_objects.create(organization=org_a, name=f'S{i}', code=f'S{i}')
        add_mark(world.ay, world.section, sub, world.et, world.student, 50 + i, name=f'E{i}')
    sub = Subject.all_objects.create(organization=org_a, name='Secret', code='SEC')
    add_mark(world.ay, world.section, sub, world.et, world.student, 99, published=False, name='Hidden')
    # announcements
    now = timezone.now()
    Announcement.all_objects.create(organization=org_a, title='For students', content='c', target_audience='students',
                                    is_published=True, publish_date=now - timedelta(hours=1))
    Announcement.all_objects.create(organization=org_a, title='Staff only', content='c', target_audience='staff',
                                    is_published=True, publish_date=now - timedelta(hours=1))
    Announcement.all_objects.create(organization=org_a, title='Draft', content='c', target_audience='all',
                                    is_published=False, publish_date=now - timedelta(hours=1))
    # next exam
    Exam.objects.create(exam_type=world.et, academic_year=world.ay, grade=world.section.grade, subject=world.subject,
                        name='Upcoming', max_marks=100, exam_date=t + timedelta(days=9))

    with django_assert_max_num_queries(19):
        d = world.client.get(HOME).data
    assert [x['period'] for x in d['timetable_today']] == ['Period 1']
    assert d['timetable_today'][0]['subject'] == 'Maths'
    month = d['attendance']['this_month']
    assert d['attendance']['last_5_days'][0]['status'] == 'present'
    assert len(d['attendance']['last_5_days']) == 3
    assert month['absent'] >= 0 and month['total_days'] >= 1
    assert d['homework']['pending_count'] == 2 and d['homework']['overdue_count'] == 1
    assert [h['title'] for h in d['homework']['next_due']] == ['Soon', 'Later']
    assert len(d['latest_results']) == 3
    assert 'Hidden' not in str(d['latest_results']) and all(r['marks_obtained'] != 99 for r in d['latest_results'])
    assert [a['title'] for a in d['announcements']] == ['For students']
    assert d['next_exam']['name'] == 'Upcoming' and d['next_exam']['days_until'] == 9
    assert h1  # silence linters


def test_home_is_isolated_between_students_and_schools(world, org_a, org_b, make_client):
    add_hw(world.ay, world.section, world.subject, 'Mine')
    # a second student in the same section with their own results
    other = student_client(org_a, make_client, world.section)
    add_mark(world.ay, world.section, world.subject, world.et, other.student, 77)
    assert world.client.get(GRADES).data['exams'] == []
    assert len(other.get(GRADES).data['exams']) == 1
    # a student from another school sees nothing of school A
    ay_b, sec_b, _, _ = make_world(org_b)
    b = student_client(org_b, make_client, sec_b)
    assert b.get(ASSIGN).data['results'] == []
    assert b.get(HOME).data['homework']['pending_count'] == 0
    # school A student asking with school B header still works on own record only
    cross = make_client(org_a, 'student', header_org=org_b)
    make_student(org_a, section=world.section, user_profile=cross.profile)
    assert cross.get(ASSIGN).status_code in (403, 404)


def test_archived_homework_is_excluded_everywhere(world):
    """Teachers archive homework that has submissions (is_active=False): students stop seeing it."""
    hw = add_hw(world.ay, world.section, world.subject, 'Archived', due=2, is_active=False)
    HomeworkSubmission.objects.create(homework=hw, student=world.student, status='submitted',
                                      submitted_at=timezone.now())
    home = world.client.get(HOME).data['homework']
    assert home['pending_count'] == 0 and home['next_due'] == []
    assert world.client.get(ASSIGN).data['results'] == []
    assert world.client.get(ASSIGN).data['summary']['total'] == 0
    assert 'homework_streak' not in {a['type'] for a in world.client.get(ACH).data['achievements']}


# ---------------------------------------------------------------- grades
def test_grades_published_only_with_averages_and_rank(world, org_a, django_assert_max_num_queries):
    sci = Subject.all_objects.create(organization=org_a, name='Science', code='SCI')
    add_mark(world.ay, world.section, world.subject, world.et, world.student, 80, name='HY Maths')
    add_mark(world.ay, world.section, sci, world.et, world.student, 60, name='HY Science')
    art = Subject.all_objects.create(organization=org_a, name='Art', code='ART')
    eng = Subject.all_objects.create(organization=org_a, name='English', code='ENG')
    add_mark(world.ay, world.section, art, world.et, world.student, 99, published=False, name='Unpublished exam')
    add_mark(world.ay, world.section, eng, world.et, world.student, 98, status='draft', name='Draft mark')
    ExamResult.objects.create(student=world.student, exam_type=world.et, academic_year=world.ay,
                              section=world.section, percentage=Decimal('70'), grade='B+', rank=2,
                              total_marks_obtained=140, total_max_marks=200, is_published=True,
                              published_at=timezone.now())
    ExamResult.objects.filter(student=world.student).update(rank=2, percentage=Decimal('70'), grade='B+')
    with django_assert_max_num_queries(11):
        r = world.client.get(GRADES)
    assert r.status_code == 200
    assert r.data['count'] == 1
    g = r.data['exams'][0]
    assert g['exam_type']['name'] == 'Half Yearly'
    assert {s['exam_name'] for s in g['subjects']} == {'HY Maths', 'HY Science'}
    assert g['result']['rank'] == 2 and g['result']['percentage'] == 70.0
    maths = next(s for s in g['subjects'] if s['subject'] == 'Maths')
    assert maths['marks_obtained'] == 80.0 and maths['max_marks'] == 100.0 and maths['percentage'] == 80.0
    assert maths['grade'] == 'A'
    assert {a['subject']: a['average'] for a in r.data['subject_averages']} == {'Maths': 80.0, 'Science': 60.0}
    assert r.data['overall_average'] == 70.0
    assert {s['marks_obtained'] for s in g['subjects']} == {80.0, 60.0}


def test_unpublished_result_rank_hidden(world):
    add_mark(world.ay, world.section, world.subject, world.et, world.student, 80)
    ExamResult.objects.create(student=world.student, exam_type=world.et, academic_year=world.ay,
                              section=world.section, percentage=Decimal('80'), rank=1, is_published=False)
    assert world.client.get(GRADES).data['exams'][0]['result'] is None


def test_grades_empty(world):
    d = world.client.get(GRADES).data
    assert d['exams'] == [] and d['subject_averages'] == [] and d['overall_average'] is None


def test_students_never_see_each_others_marks(world, org_a, make_client):
    other = student_client(org_a, make_client, world.section)
    add_mark(world.ay, world.section, world.subject, world.et, other.student, 91, name='Theirs')
    assert world.client.get(GRADES).data['exams'] == []
    assert 'Theirs' in str(other.get(GRADES).data)


# ----------------------------------------------------------- assignments
def test_assignments_list_states(world, org_a, make_client, django_assert_max_num_queries):
    pending = add_hw(world.ay, world.section, world.subject, 'P', due=2)
    over = add_hw(world.ay, world.section, world.subject, 'O', due=-1)
    done = add_hw(world.ay, world.section, world.subject, 'S', due=2)
    late = add_hw(world.ay, world.section, world.subject, 'L', due=-3)
    graded = add_hw(world.ay, world.section, world.subject, 'G', due=-5)
    add_hw(world.ay, world.section, world.subject, 'inactive', is_active=False)
    HomeworkSubmission.objects.create(homework=done, student=world.student, status='submitted',
                                      submitted_at=timezone.now(), submission_text='mine')
    HomeworkSubmission.objects.create(homework=late, student=world.student, status='late_submission',
                                      submitted_at=timezone.now())
    HomeworkSubmission.objects.create(homework=graded, student=world.student, status='submitted',
                                      submitted_at=timezone.now() - timedelta(days=6), marks_obtained=Decimal('8'),
                                      max_marks=Decimal('10'), teacher_feedback='Good', graded_at=timezone.now())
    # another student's submission to the same homework must not leak
    other = student_client(org_a, make_client, world.section)
    HomeworkSubmission.objects.create(homework=pending, student=other.student, status='submitted',
                                      submitted_at=timezone.now(), submission_text='SECRET-OTHER')
    with django_assert_max_num_queries(11):
        r = world.client.get(ASSIGN)
    assert r.status_code == 200
    by = {x['title']: x for x in r.data['results']}
    assert set(by) == {'P', 'O', 'S', 'L', 'G'}
    assert by['P']['status'] == 'pending' and by['P']['can_submit'] and by['P']['submission'] is None
    assert by['O']['status'] == 'pending' and by['O']['is_overdue']
    assert by['S']['status'] == 'submitted' and by['S']['submission']['text'] == 'mine'
    assert by['L']['status'] == 'late'
    assert by['G']['status'] == 'graded' and by['G']['grade']['percentage'] == 80.0
    assert by['G']['grade']['feedback'] == 'Good'
    assert r.data['summary'] == {'pending': 2, 'submitted': 1, 'late': 1, 'graded': 1, 'overdue': 1, 'total': 5}
    assert 'SECRET-OTHER' not in str(r.data)
    only = world.client.get(ASSIGN, {'status': 'graded'}).data
    assert [x['title'] for x in only['results']] == ['G']
    assert r.data['submissions_enabled'] is True


def test_assignments_other_section_hidden_and_paginated(world):
    other_sec = Section.objects.create(grade=world.section.grade, name='B', academic_year=world.ay)
    add_hw(world.ay, other_sec, world.subject, 'Other section')
    for i in range(5):
        add_hw(world.ay, world.section, world.subject, f'H{i}', due=i)
    d = world.client.get(ASSIGN, {'page_size': 2, 'page': 2}).data
    assert d['count'] == 5 and len(d['results']) == 2
    assert 'Other section' not in str(world.client.get(ASSIGN).data)


def test_submit_text_and_file(world):
    hw = add_hw(world.ay, world.section, world.subject)
    f = SimpleUploadedFile('work.pdf', b'%PDF-1.4 test', content_type='application/pdf')
    r = world.client.post(submit_url(hw), {'submission_text': 'my answer', 'file': f}, format='multipart')
    assert r.status_code == 201, r.content
    assert r.data['status'] == 'submitted' and r.data['submission']['file_name'].endswith('.pdf')
    sub = HomeworkSubmission.objects.get(homework=hw, student=world.student)
    assert sub.submission_text == 'my answer' and sub.status == 'submitted' and sub.submitted_at
    # only one submission per homework
    again = world.client.post(submit_url(hw), {'submission_text': 'again'}, format='json')
    assert again.status_code == 409
    assert HomeworkSubmission.objects.filter(homework=hw, student=world.student).count() == 1


def test_submit_after_due_is_marked_late(world):
    hw = add_hw(world.ay, world.section, world.subject, due=-2)
    r = world.client.post(submit_url(hw), {'submission_text': 'sorry'}, format='json')
    assert r.status_code == 201
    assert r.data['status'] == 'late'
    assert HomeworkSubmission.objects.get(homework=hw).status == 'late_submission'


def test_submit_completes_not_started_row(world):
    hw = add_hw(world.ay, world.section, world.subject)
    HomeworkSubmission.objects.create(homework=hw, student=world.student, status='in_progress')
    assert world.client.post(submit_url(hw), {'submission_text': 'x'}, format='json').status_code == 201
    assert HomeworkSubmission.objects.filter(homework=hw).count() == 1


def test_submit_validation(world):
    hw = add_hw(world.ay, world.section, world.subject)
    assert world.client.post(submit_url(hw), {}, format='json').status_code == 400
    assert world.client.post(submit_url(hw), {'submission_text': 'x' * 5001}, format='json').status_code == 400
    bad = SimpleUploadedFile('virus.exe', b'MZ', content_type='application/octet-stream')
    assert world.client.post(submit_url(hw), {'file': bad}, format='multipart').status_code == 400
    big = SimpleUploadedFile('big.pdf', b'%PDF' + b'0' * (10 * 1024 * 1024 + 10), content_type='application/pdf')
    assert world.client.post(submit_url(hw), {'file': big}, format='multipart').status_code == 400
    assert not HomeworkSubmission.objects.exists()


def test_cannot_submit_graded_or_foreign_homework(world, org_a, org_b, make_client):
    graded = add_hw(world.ay, world.section, world.subject)
    HomeworkSubmission.objects.create(homework=graded, student=world.student, status='submitted',
                                      submitted_at=timezone.now(), marks_obtained=Decimal('5'))
    assert world.client.post(submit_url(graded), {'submission_text': 'x'}, format='json').status_code == 409
    # other section
    other_sec = Section.objects.create(grade=world.section.grade, name='B', academic_year=world.ay)
    assert world.client.post(submit_url(add_hw(world.ay, other_sec, world.subject)),
                             {'submission_text': 'x'}, format='json').status_code == 404
    # another school
    ay_b, sec_b, sub_b, _ = make_world(org_b)
    assert world.client.post(submit_url(add_hw(ay_b, sec_b, sub_b)),
                             {'submission_text': 'x'}, format='json').status_code == 404
    # inactive / malformed id
    assert world.client.post(submit_url(add_hw(world.ay, world.section, world.subject, is_active=False)),
                             {'submission_text': 'x'}, format='json').status_code == 404
    assert world.client.post(f'{ASSIGN}not-a-uuid/submit/', {'submission_text': 'x'}, format='json').status_code == 404


def test_student_cannot_submit_for_another_student(world, org_a, make_client):
    other = student_client(org_a, make_client, world.section)
    hw = add_hw(world.ay, world.section, world.subject)
    r = other.post(submit_url(hw), {'submission_text': 'mine', 'student': str(world.student.id)}, format='json')
    assert r.status_code == 201
    assert HomeworkSubmission.objects.get(homework=hw).student_id == other.student.id


# --------------------------------------------------------- achievements
def test_achievements_empty_has_hint_and_rules(world):
    d = world.client.get(ACH).data
    assert d['achievements'] == [] and d['count'] == 0
    assert d['hint'] and len(d['how_it_works']) == 5


def test_score_and_rank_achievements_published_only(world, org_a, django_assert_max_num_queries):
    add_mark(world.ay, world.section, world.subject, world.et, world.student, 95, name='HY Maths')
    sci = Subject.all_objects.create(organization=org_a, name='Science', code='SCI')
    art = Subject.all_objects.create(organization=org_a, name='Art', code='ART')
    add_mark(world.ay, world.section, art, world.et, world.student, 99, published=False, name='Hidden Art')
    add_mark(world.ay, world.section, sci, world.et, world.student, 89, name='HY Sci')
    ExamResult.objects.create(student=world.student, exam_type=world.et, academic_year=world.ay,
                              section=world.section, percentage=Decimal('92'), rank=3, is_published=True,
                              published_at=timezone.now())
    with django_assert_max_num_queries(13):
        d = world.client.get(ACH).data
    types = sorted(a['type'] for a in d['achievements'])
    assert types == ['score_90', 'top_3_rank']
    score = next(a for a in d['achievements'] if a['type'] == 'score_90')
    assert 'HY Maths' in score['evidence'] and '95' in score['title']
    assert 'Hidden Art' not in str(d) and 'Art' not in str([a['title'] for a in d['achievements']])


def test_unpublished_rank_gives_nothing(world):
    ExamResult.objects.create(student=world.student, exam_type=world.et, academic_year=world.ay,
                              section=world.section, percentage=Decimal('99'), rank=1, is_published=False)
    ExamResult.objects.create(student=make_student(world.org, section=world.section),
                              exam_type=world.et, academic_year=world.ay, section=world.section, rank=5,
                              is_published=True)
    assert world.client.get(ACH).data['achievements'] == []


def _attend(world, days, status='present'):
    for d in days:
        Attendance.objects.create(student=world.student, section=world.section, academic_year=world.ay,
                                  date=d, status=status)


def test_attendance_95_and_perfect_month(world):
    t = today()
    first_this = t.replace(day=1)
    prev_last = first_this - timedelta(days=1)
    prev_days = [date(prev_last.year, prev_last.month, d) for d in range(1, prev_last.day + 1)]
    _attend(world, prev_days)
    d = world.client.get(ACH).data
    keys = {a['type'] for a in d['achievements']}
    assert 'perfect_attendance' in keys and 'attendance_95' in keys
    perfect = next(a for a in d['achievements'] if a['type'] == 'perfect_attendance')
    assert calendar.month_name[prev_last.month] in perfect['title']


def test_one_absence_breaks_perfect_month(world):
    t = today()
    prev_last = t.replace(day=1) - timedelta(days=1)
    days = [date(prev_last.year, prev_last.month, d) for d in range(1, 21)]
    _attend(world, days[:-1])
    _attend(world, days[-1:], 'absent')
    types = {a['type'] for a in world.client.get(ACH).data['achievements']}
    assert 'perfect_attendance' not in types
    assert 'attendance_95' in types      # 19 of 20 days is exactly 95%


def test_below_95_percent_not_awarded(world):
    t = today()
    base = t - timedelta(days=60)
    _attend(world, [base + timedelta(days=i) for i in range(18)])
    _attend(world, [base + timedelta(days=18 + i) for i in range(2)], 'absent')   # 90%
    types = {a['type'] for a in world.client.get(ACH).data['achievements']}
    assert 'attendance_95' not in types


def test_current_month_is_never_perfect_yet(world):
    t = today()
    _attend(world, [t.replace(day=1) + timedelta(days=i) for i in range(0, t.day)])
    types = {a['type'] for a in world.client.get(ACH).data['achievements']}
    assert 'perfect_attendance' not in types


def _on_time(world, n, start_due=-20):
    out = []
    for i in range(n):
        hw = add_hw(world.ay, world.section, world.subject, f'S{i}', due=start_due + i)
        HomeworkSubmission.objects.create(homework=hw, student=world.student, status='submitted',
                                          submitted_at=timezone.now() - timedelta(days=30))
        out.append(hw)
    return out


def test_homework_streak(world):
    _on_time(world, 4)
    assert 'homework_streak' not in {a['type'] for a in world.client.get(ACH).data['achievements']}
    add_hw(world.ay, world.section, world.subject, 'fifth', due=-5)
    hw = Homework.objects.get(title='fifth')
    HomeworkSubmission.objects.create(homework=hw, student=world.student, status='submitted',
                                      submitted_at=timezone.now() - timedelta(days=30))
    items = [a for a in world.client.get(ACH).data['achievements'] if a['type'] == 'homework_streak']
    assert len(items) == 1 and '5' in items[0]['title']


def test_missed_homework_breaks_streak(world):
    hws = _on_time(world, 6)
    HomeworkSubmission.objects.filter(homework=hws[2]).delete()          # miss one in the middle -> 3 + 3
    assert 'homework_streak' not in {a['type'] for a in world.client.get(ACH).data['achievements']}


def test_late_homework_is_not_on_time(world):
    hws = _on_time(world, 5)
    HomeworkSubmission.objects.filter(homework=hws[4]).update(status='late_submission')
    assert 'homework_streak' not in {a['type'] for a in world.client.get(ACH).data['achievements']}


def test_other_students_achievements_not_shared(world, org_a, make_client):
    other = student_client(org_a, make_client, world.section)
    add_mark(world.ay, world.section, world.subject, world.et, other.student, 99)
    assert world.client.get(ACH).data['achievements'] == []
    assert other.get(ACH).data['count'] == 1


# ------------------------------------------------------------------ demo
@pytest.mark.django_db
def test_demo_student_portal_is_rich():
    from django.core.cache import cache
    from rest_framework.test import APIClient
    from tenants.demo import DEMO_ORG_SLUG, get_or_create_demo_environment

    cache.clear()
    get_or_create_demo_environment()
    client = APIClient()
    r = client.post('/tenants/demo-login/', {'role': 'student'}, format='json')
    assert r.status_code == 200, r.content
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {r.data['access']}", HTTP_X_ORG_SLUG=DEMO_ORG_SLUG)

    home = client.get(HOME).data
    assert home['student']['name'] == 'Ishaan Verma' and home['student']['grade_name'] == 'Class 9' and home['student']['section_letter'] == 'A'
    assert home['attendance']['this_month']['total_days'] > 0 or home['attendance']['last_5_days']
    assert home['homework']['pending_count'] >= 1
    assert home['latest_results'] and home['announcements']

    grades = client.get(GRADES).data
    assert grades['exams'] and len(grades['exams'][0]['subjects']) >= 5
    assert grades['overall_average'] and grades['exams'][0]['result']['rank']

    assign = client.get(ASSIGN).data
    s = assign['summary']
    assert s['pending'] >= 1 and s['graded'] >= 1 and (s['submitted'] + s['graded']) >= 3

    ach = client.get(ACH).data
    assert ach['count'] >= 2
    assert {'attendance_95', 'homework_streak', 'score_90'} <= {a['type'] for a in ach['achievements']}
