"""Teacher dashboard, subject analysis, exam_results rank and staff export (reports app)."""
from datetime import date, time, timedelta
from decimal import Decimal

from django.utils import timezone

from academics.models import Attendance, SubjectTeacher
from hr.models import StaffAttendance
from timetable.models import Period, SubstitutionEntry, TimetableEntry, TimetableTemplate
from .acad_helpers import (
    make_exam, make_exam_type, make_mark, make_section, make_student, make_subject, make_year,
)
from .ops_a_helpers import make_department, make_employee

DASH = '/reports/dashboard/teacher_dashboard/'
SUBJ = '/reports/academic-reports/subject_analysis/'
RES = '/reports/academic-reports/exam_results/'
EXPORT = '/reports/export/'


def _teacher(org, make_client):
    c = make_client(org, 'school_staff')
    c.emp = make_employee(org, c.user)
    return c


def _template(section):
    return TimetableTemplate.objects.create(name='T', academic_year=section.academic_year, is_default=True)


def _period(org, order=1, start=time(8), end=time(9), ptype='regular'):
    return Period.all_objects.create(organization=org, name=f'P{order}', start_time=start, end_time=end,
                                     display_order=order, period_type=ptype)


def _setup(org, make_client):
    t = _teacher(org, make_client)
    sec = make_section(org)
    subj = make_subject(org)
    SubjectTeacher.objects.create(section=sec, subject=subj, teacher=t.profile, academic_year=sec.academic_year)
    return t, sec, subj


def test_dashboard_roles(org_a, make_client):
    assert make_client(org_a, 'parent').get(DASH).status_code == 403
    assert make_client(org_a, 'student').get(DASH).status_code == 403
    assert make_client(org_a, 'school_staff').get(DASH).status_code == 200


def test_dashboard_assignments_include_subject_name(org_a, make_client):
    t, sec, subj = _setup(org_a, make_client)
    make_student(org_a, sec)
    r = t.get(DASH)
    assert r.status_code == 200, r.content
    a = r.data['assignments']
    assert len(a) == 1 and a[0]['subject_name'] == subj.name and a[0]['total_students'] == 1
    assert r.data['sections'][0]['subject_names'] == [subj.name]
    assert r.data['schedule'] == [] and r.data['tasks'] == []
    assert r.data['performance_summary']['average_percentage'] is None


def test_dashboard_schedule_today_only_own(org_a, make_client):
    t, sec, subj = _setup(org_a, make_client)
    other = _teacher(org_a, make_client)
    tpl = _template(sec)
    p1, p2 = _period(org_a, 1), _period(org_a, 2, time(9), time(10))
    today = timezone.localdate().weekday()
    TimetableEntry.objects.create(template=tpl, section=sec, subject=subj, teacher=t.emp, period=p1,
                                  day_of_week=today, room='R1')
    TimetableEntry.objects.create(template=tpl, section=sec, subject=subj, teacher=other.emp, period=p2,
                                  day_of_week=today)
    TimetableEntry.objects.create(template=tpl, section=sec, subject=subj, teacher=t.emp, period=p2,
                                  day_of_week=(today + 1) % 7)
    r = t.get(DASH)
    assert [s['period'] for s in r.data['schedule']] == [1]
    item = r.data['schedule'][0]
    assert item['subject_name'] == subj.name and item['room'] == 'R1' and item['time_slot'] == '08:00 - 09:00'
    assert item['is_substitution'] is False
    # attendance not marked -> task
    kinds = [x['task_type'] for x in r.data['tasks']]
    assert kinds == ['attendance']
    # once marked the task disappears
    stu = make_student(org_a, sec)
    Attendance.objects.create(student=stu, section=sec, academic_year=sec.academic_year,
                              date=timezone.localdate(), status='present')
    assert t.get(DASH).data['tasks'] == []


def test_dashboard_substitutions(org_a, make_client):
    t, sec, subj = _setup(org_a, make_client)
    other = _teacher(org_a, make_client)
    tpl = _template(sec)
    today = timezone.localdate()
    p1, p2 = _period(org_a, 1), _period(org_a, 2, time(9), time(10))
    mine = TimetableEntry.objects.create(template=tpl, section=sec, subject=subj, teacher=t.emp, period=p1,
                                         day_of_week=today.weekday())
    theirs = TimetableEntry.objects.create(template=tpl, section=sec, subject=subj, teacher=other.emp,
                                           period=p2, day_of_week=today.weekday())
    # my period is covered by someone else; I cover theirs (approved) and have a pending one tomorrow
    SubstitutionEntry.objects.create(original_entry=mine, substitute_teacher=other.emp, date=today,
                                     reason='x', status='approved')
    SubstitutionEntry.objects.create(original_entry=theirs, substitute_teacher=t.emp, date=today,
                                     reason='x', status='approved')
    r = t.get(DASH)
    assert [(s['period'], s['is_substitution']) for s in r.data['schedule']] == [(2, True)]
    SubstitutionEntry.objects.create(original_entry=theirs, substitute_teacher=t.emp,
                                     date=today + timedelta(days=1), reason='y', status='pending')
    tasks = [x for x in t.get(DASH).data['tasks'] if x['task_type'] == 'substitution']
    assert len(tasks) == 1 and tasks[0]['priority'] == 'medium'
    # the other teacher does not see my pending substitution as a task
    assert [x for x in other.get(DASH).data['tasks'] if x['task_type'] == 'substitution'] == []


def test_dashboard_exams_tasks_and_performance(org_a, make_client):
    t, sec, subj = _setup(org_a, make_client)
    s1, s2 = make_student(org_a, sec, roll='1'), make_student(org_a, sec, roll='2')
    today = timezone.localdate()
    et = make_exam_type(org_a)
    upcoming = make_exam(org_a, section=sec, subject=subj, exam_type=et, exam_date=today + timedelta(days=5))
    past = make_exam(org_a, section=sec, subject=subj, exam_type=make_exam_type(org_a),
                     exam_date=today - timedelta(days=2), is_published=True,
                     passing_marks=Decimal('40'))
    make_mark(past, s1, 80)  # 80% pass; s2 missing -> pending
    r = t.get(DASH)
    assert [e['exam_id'] for e in r.data['upcoming_exams']] == [str(upcoming.id)]
    assert r.data['upcoming_exams'][0]['subject_name'] == subj.name
    recent = r.data['recent_exams'][0]
    assert recent['exam_id'] == str(past.id) and recent['evaluated'] == 1 and recent['pending'] == 1
    marks_tasks = [x for x in r.data['tasks'] if x['task_type'] == 'marks']
    assert len(marks_tasks) == 1 and marks_tasks[0]['exam_id'] == str(past.id)
    perf = r.data['performance_summary']
    assert perf['average_percentage'] == 80.0 and perf['pass_rate'] == 100.0 and perf['excellent_count'] == 1
    make_mark(past, s2, 20)
    perf = t.get(DASH).data['performance_summary']
    assert perf['average_percentage'] == 50.0 and perf['pass_rate'] == 50.0
    assert [x for x in t.get(DASH).data['tasks'] if x['task_type'] == 'marks'] == []


def test_dashboard_unpublished_not_in_performance_and_other_subject_hidden(org_a, make_client):
    t, sec, subj = _setup(org_a, make_client)
    s1 = make_student(org_a, sec)
    draft = make_exam(org_a, section=sec, subject=subj, exam_date=timezone.localdate() - timedelta(days=1))
    make_mark(draft, s1, 90)
    foreign = make_exam(org_a, section=sec, subject=make_subject(org_a),
                        exam_date=timezone.localdate() + timedelta(days=2))
    r = t.get(DASH)
    assert r.data['performance_summary']['average_percentage'] is None
    assert foreign.id.hex not in str(r.data).replace('-', '')


def test_dashboard_tenant_isolation(org_a, org_b, make_client):
    t, sec, subj = _setup(org_a, make_client)
    make_student(org_a, sec)
    # same user header-switched to B sees nothing of A
    c = make_client(org_a, 'school_staff', header_org=org_b)
    assert c.get(DASH).status_code in (403, 404)
    tb = _teacher(org_b, make_client)
    r = tb.get(DASH)
    assert r.status_code == 200 and r.data['assignments'] == [] and r.data['sections'] == []


def _published_exam(org, sec, subj, marks, **kw):
    ex = make_exam(org, section=sec, subject=subj, is_published=True, **kw)
    for i, m in enumerate(marks):
        make_mark(ex, make_student(org, sec, roll=str(i + 1)), m)
    return ex


def test_subject_analysis_lists(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    sec, subj = make_section(org_a), make_subject(org_a)
    _published_exam(org_a, sec, subj, [90, 50, 20], exam_date=date(2025, 7, 1))
    _published_exam(org_a, sec, subj, [100], exam_date=date(2025, 8, 1))
    r = admin.get(SUBJ, {'subject': str(subj.id)})
    assert r.status_code == 200, r.content
    assert r.data['total_exams'] == 2
    assert [t['total_students'] for t in r.data['exam_wise_trend']] == [3, 1]
    assert r.data['exam_wise_trend'][0]['exam_date'] == '2025-07-01'
    assert r.data['exam_wise_trend'][0]['pass_percentage'] == 66.67
    top = r.data['top_performers']
    assert top[0]['average_percentage'] == 100.0 and top[0]['class_name']
    weak = r.data['weak_performers']
    assert weak[0]['average_percentage'] == 20.0 and weak[0]['needs_attention'] is True
    assert not {w['student_id'] for w in weak} & {x['student_id'] for x in top}
    assert r.data['grade_wise_performance'][0]['student_count'] == 4
    assert sum(g['count'] for g in r.data['grade_distribution']) == 4
    assert r.data['count'] == 1


def test_subject_analysis_published_only_and_isolated(org_a, org_b, make_client):
    admin = make_client(org_a, 'school_admin')
    sec, subj = make_section(org_a), make_subject(org_a)
    draft = make_exam(org_a, section=sec, subject=subj, is_published=False)
    make_mark(draft, make_student(org_a, sec), 10)
    secb, subjb = make_section(org_b), make_subject(org_b)
    _published_exam(org_b, secb, subjb, [70])
    r = admin.get(SUBJ)
    assert r.data['count'] == 0 and r.data['top_performers'] == [] and r.data['exam_wise_trend'] == []
    assert admin.get(SUBJ, {'subject': str(subjb.id)}).data['top_performers'] == []


def test_subject_analysis_roles(org_a, make_client):
    for role in ('parent', 'student'):
        assert make_client(org_a, role).get(SUBJ).status_code == 403
    assert make_client(org_a, 'school_staff').get(SUBJ).status_code == 200


def test_exam_results_rank_with_ties(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    sec, subj = make_section(org_a), make_subject(org_a)
    ex = _published_exam(org_a, sec, subj, [90, 70, 70, 50])
    ranks = sorted(r['rank'] for r in admin.get(RES, {'exam': str(ex.id)}).data['results'])
    assert ranks == [1, 2, 2, 4]


def test_exam_results_rank_none_for_absent(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    sec = make_section(org_a)
    ex = make_exam(org_a, section=sec, subject=make_subject(org_a))
    make_mark(ex, make_student(org_a, sec), None, is_absent=True)
    assert admin.get(RES, {'exam': str(ex.id)}).data['results'][0]['rank'] is None


# ---- staff export -------------------------------------------------------

def _post(c, fmt, **filters):
    return c.post(EXPORT, {'report_type': 'staff', 'format': fmt, 'filters': filters}, format='json')


def test_staff_export_all_formats(org_a, make_client):
    admin = make_client(org_a, 'school_admin')
    dept = make_department(org_a, name='Science')
    emp = make_employee(org_a, department=dept, code='E-ONE')
    StaffAttendance.objects.create(employee=emp, date=timezone.localdate(), status='absent')
    for fmt, ctype, magic in (('csv', 'text/csv', b'employee_code'), ('excel', 'spreadsheetml', b'PK'),
                              ('pdf', 'application/pdf', b'%PDF')):
        r = _post(admin, fmt)
        assert r.status_code == 200, (fmt, r.content)
        assert ctype in r['Content-Type']
        assert r.content.startswith(magic) or magic in r.content[:200]
    csv_body = _post(admin, 'csv').content.decode()
    assert 'E-ONE' in csv_body and 'Science' in csv_body
    line = [ln for ln in csv_body.splitlines() if 'E-ONE' in ln][0].split(',')
    assert 'absent' not in line and '1' in line  # days_absent = 1
    assert 'E-ONE' not in _post(admin, 'csv', department=str(make_department(org_a).id)).content.decode()
    assert _post(admin, 'csv', department='nope').status_code == 400


def test_staff_export_roles_and_isolation(org_a, org_b, make_client):
    make_employee(org_b, code='B-SECRET')
    make_employee(org_a, code='A-VISIBLE')
    for role in ('school_staff', 'parent', 'student'):
        assert _post(make_client(org_a, role), 'csv').status_code == 403
    body = _post(make_client(org_a, 'school_admin'), 'csv').content.decode()
    assert 'A-VISIBLE' in body and 'B-SECRET' not in body
