"""Principal "Today" dashboard: numbers against seeded fixtures, tenancy, roles, query ceiling."""
import itertools
from datetime import date, time, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from academics.models import Attendance, Section
from communications.models import Announcement
from fees.models import FeePayment, FeeStructure, FeeType, StudentFee
from hr.models import Holiday, LeaveRequest, StaffAttendance
from id_cards.models import IDCard
from student_certificates.models import CertificateRequest, CertificateTemplate
from timetable.models import Period, SubstitutionEntry, TimetableEntry, TimetableTemplate
from workflows.models import ApprovalWorkflow, Request, RequestType
from .money_helpers import link_parent, make_grade, make_section, make_student, make_year
from .ops_a_helpers import make_employee, make_leave_type

pytestmark = pytest.mark.django_db

URL = '/reports/dashboard/principal_today/'
TODAY = timezone.localdate()


_codes = itertools.count(1)


def _fee(org, student, year, grade, amount, due_days, ltype='none', value='0'):
    ft = FeeType.objects.create(organization=org, name='Tuition', code=f'PT{next(_codes)}')
    fs = FeeStructure.objects.create(
        fee_type=ft, academic_year=year, grade=grade, amount=Decimal(amount),
        late_fee_type=ltype, late_fee_per_day=Decimal(value), grace_days=0)
    return StudentFee.objects.create(
        student=student, fee_structure=fs, academic_year=year, amount=Decimal(amount),
        final_amount=Decimal(amount), due_date=TODAY + timedelta(days=due_days))


@pytest.fixture
def school(org_a):
    """Two sections, a sibling family with late fees, a bigger single family, a paid fee."""
    year = make_year(org_a)
    grade = make_grade(year)
    s1 = make_section(grade)
    s2 = Section.objects.create(grade=grade, name='B', academic_year=year)
    a1, a2, a3 = (make_student(org_a, s1) for _ in range(3))
    b1, b2 = (make_student(org_a, s2) for _ in range(2))
    ctx = dict(year=year, grade=grade, s1=s1, s2=s2, a1=a1, a2=a2, a3=a3, b1=b1, b2=b2)
    return ctx


def _seed_money(org_a, c, make_client):
    pc = make_client(org_a, 'parent')
    link_parent(org_a, pc.profile, c['a1'])
    link_parent(org_a, pc.profile, c['a2'])
    y, g = c['year'], c['grade']
    c['f1'] = _fee(org_a, c['a1'], y, g, '1000.00', -10, 'daily_fixed', '10')  # 1000 + 100 late
    c['f2'] = _fee(org_a, c['a2'], y, g, '500.00', -5)                         # 500
    c['f3'] = _fee(org_a, c['a3'], y, g, '2000.00', -1)                        # 2000, own family
    c['f4'] = _fee(org_a, c['b1'], y, g, '400.00', 3)                          # not due yet
    paid = _fee(org_a, c['b2'], y, g, '1000.00', -20)
    FeePayment.objects.create(student_fee=paid, amount=Decimal('300'), payment_date=TODAY)
    FeePayment.objects.create(student_fee=paid, amount=Decimal('200'), payment_date=TODAY.replace(day=1) - timedelta(days=1))
    StudentFee.objects.filter(pk=paid.pk).update(status='paid', paid_amount=Decimal('1000'))
    return pc


def test_money_numbers_include_late_fees(org_a, make_client, school):
    _seed_money(org_a, school, make_client)
    admin = make_client(org_a, 'school_admin')
    r = admin.get(URL)
    assert r.status_code == 200, r.content
    m = r.data['money']
    assert m['collected_today'] == 300.0
    assert m['collected_month'] == 300.0  # last month's 200 excluded
    assert m['pending_amount'] == 1100 + 500 + 2000 + 400
    assert m['overdue_amount'] == 1100 + 500 + 2000  # late fee on f1 included
    assert m['overdue_fee_count'] == 3 and m['overdue_family_count'] == 2
    # expected = paid fee 1000 + due-by-today fees (1100 + 500 + 2000); collected 1000
    assert m['expected_amount'] == 4600.0
    assert m['collected_percent'] == round(1000 / 4600 * 100, 1)


def test_top_overdue_groups_siblings_by_parent(org_a, make_client, school):
    _seed_money(org_a, school, make_client)
    top = make_client(org_a, 'school_admin').get(URL).data['money']['top_overdue']
    assert [f['amount_due'] for f in top] == [2000.0, 1600.0]
    sib = top[1]
    assert sib['family'] == 'Par Ent' and sib['phone'] == '9999999999'
    assert len(sib['students']) == 2 and sib['fee_count'] == 2 and sib['days_overdue'] == 10
    assert top[0]['family'] == school['a3'].full_name  # no parent linked: shown by student


def test_top_overdue_capped_at_five(org_a, make_client, school):
    y, g = school['year'], school['grade']
    for i in range(7):
        _fee(org_a, make_student(org_a, school['s1']), y, g, f'{100 + i}.00', -2)
    top = make_client(org_a, 'school_admin').get(URL).data['money']['top_overdue']
    assert len(top) == 5 and top[0]['amount_due'] == 106.0


def test_empty_school_is_all_zero_not_error(org_a, make_client):
    r = make_client(org_a, 'school_admin').get(URL)
    assert r.status_code == 200
    d = r.data
    assert d['money']['collected_percent'] is None and d['money']['top_overdue'] == []
    assert d['attendance']['students']['enrolled'] == 0
    assert all(a['count'] == 0 for a in d['actions'])
    assert d['engagement']['signed_in_percent'] is None


def test_student_attendance_by_section_and_unmarked(org_a, make_client, school, monkeypatch):
    monkeypatch.setattr('reports.principal_today._holiday_today', lambda o, t: None)
    monkeypatch.setattr(timezone, 'localdate', lambda *a, **k: date(2026, 12, 7))  # a Monday
    s1, year = school['s1'], school['year']
    for st, status in ((school['a1'], 'present'), (school['a2'], 'absent'), (school['a3'], 'late')):
        Attendance.objects.create(student=st, section=s1, academic_year=year, date=date(2026, 12, 7), status=status)
    d = make_client(org_a, 'school_admin').get(URL).data['attendance']['students']
    assert d['enrolled'] == 5 and d['present'] == 2 and d['absent'] == 1 and d['not_marked'] == 2
    by = {r['section_id']: r for r in d['by_section']}
    assert by[str(s1.id)]['marked'] and by[str(s1.id)]['not_marked'] == 0
    assert [r['section_id'] for r in d['sections_not_marked']] == [str(school['s2'].id)]
    assert d['sections_not_marked'][0]['enrolled'] == 2


def test_holiday_suppresses_chasing(org_a, make_client, school):
    Holiday.all_objects.create(organization=org_a, name='Diwali', date=TODAY)
    d = make_client(org_a, 'school_admin').get(URL).data
    assert d['is_school_day'] is False and d['holiday'] == 'Diwali'
    assert d['attendance']['students']['sections_not_marked'] == []
    assert d['attendance']['no_teacher']['count'] == 0


def test_staff_today_and_no_teacher_periods(org_a, make_client, school, monkeypatch):
    monkeypatch.setattr(timezone, 'localdate', lambda *a, **k: date(2026, 12, 7))
    day = date(2026, 12, 7)
    here, sick, absent, leaving = (make_employee(org_a) for _ in range(4))
    StaffAttendance.objects.create(employee=here, date=day, status='checked_in')
    StaffAttendance.objects.create(employee=absent, date=day, status='absent')
    lt = make_leave_type(org_a)
    LeaveRequest.objects.create(employee=sick, leave_type=lt, start_date=day, end_date=day + timedelta(days=1),
                                reason='fever', status='approved')
    s = make_client(org_a, 'school_admin').get(URL).data['attendance']['staff']
    assert s['present'] == 1 and s['absent'] == 1 and s['on_leave'] == 1
    assert s['total'] >= 4 and s['not_checked_in'] == s['total'] - 3

    tpl = TimetableTemplate.objects.create(name='T', academic_year=school['year'], is_default=True)
    subj = __import__('tests.bugfix.acad_helpers', fromlist=['x']).make_subject(org_a)
    periods = [Period.all_objects.create(organization=org_a, name=f'P{i}', start_time=time(8 + i), end_time=time(9 + i),
                                         display_order=i, period_type='regular') for i in range(1, 5)]
    mk = lambda p, sec, teacher: TimetableEntry.objects.create(  # noqa: E731
        template=tpl, section=sec, subject=subj, teacher=teacher, period=p, day_of_week=0)
    covered = mk(periods[0], school['s1'], sick)       # on leave, approved substitute -> not listed
    pending = mk(periods[1], school['s1'], sick)       # on leave, substitute pending -> listed
    open_ = mk(periods[2], school['s1'], sick)         # on leave, nothing arranged -> listed
    nobody = mk(periods[3], school['s1'], None)        # no teacher assigned -> listed
    mk(periods[3], school['s2'], here)                 # fine
    SubstitutionEntry.objects.create(original_entry=covered, substitute_teacher=here, date=day, status='approved')
    SubstitutionEntry.objects.create(original_entry=pending, substitute_teacher=here, date=day, status='pending')
    nt = make_client(org_a, 'school_admin').get(URL).data['attendance']['no_teacher']
    got = {i['entry_id']: i for i in nt['items']}
    assert nt['count'] == 3 and set(got) == {str(pending.id), str(open_.id), str(nobody.id)}
    assert got[str(pending.id)]['substitution_status'] == 'pending'
    assert got[str(open_.id)]['substitution_status'] is None and got[str(open_.id)]['reason'] == 'on_leave'
    assert got[str(nobody.id)]['reason'] == 'no_teacher_assigned'


def test_actions_counts_and_links(org_a, org_b, make_client, school):
    admin = make_client(org_a, 'school_admin')
    emp = make_employee(org_a)
    lt = make_leave_type(org_a)
    for st in ('pending', 'partially_approved', 'approved'):
        LeaveRequest.objects.create(employee=emp, leave_type=lt, start_date=TODAY + timedelta(days=2),
                                    end_date=TODAY + timedelta(days=2), reason='r', status=st)
    wf = ApprovalWorkflow.objects.create(name='w', slug='w')
    tc = RequestType.objects.create(name='TC', slug='transfer-certificate', approval_workflow=wf)
    other = RequestType.objects.create(name='Other', slug='other', approval_workflow=wf)
    for rt, st in ((tc, 'pending_approval'), (other, 'submitted'), (other, 'draft'), (other, 'approved')):
        Request.all_objects.create(organization=org_a, request_type=rt, submitted_by=admin.user, title=f't-{st}', status=st)
    tpl = CertificateTemplate.objects.create(organization=org_a, name='b', certificate_type='bonafide',
                                             body_template='x', number_prefix='B-')
    for st in ('pending', 'issued'):
        CertificateRequest.objects.create(student=school['a1'], template=tpl, purpose='x',
                                          requested_by=admin.user, status=st)
    IDCard.all_objects.filter(organization=org_a).delete()
    IDCard.all_objects.create(organization=org_a, student=school['a1'], card_number='K-1', status='ready_to_print')
    IDCard.all_objects.create(organization=org_a, student=school['a2'], card_number='K-2', status='printed')
    Announcement.all_objects.create(organization=org_a, title='Draft', content='c', created_by=admin.user)
    Announcement.all_objects.create(organization=org_a, title='Live', content='c', created_by=admin.user,
                                    is_published=True)

    acts = {a['key']: a for a in admin.get(URL).data['actions']}
    assert acts['leave_approvals']['count'] == 2 and acts['leave_approvals']['link'] == '/admin/leave-approvals'
    assert acts['leave_approvals']['items'][0]['title']
    assert acts['workflow_approvals']['count'] == 2 and acts['workflow_approvals']['transfer_certificates'] == 1
    assert acts['certificate_requests']['count'] == 1
    assert acts['id_cards_ready']['count'] == 1
    assert acts['announcement_drafts']['count'] == 1
    assert acts['announcement_drafts']['items'][0]['title'] == 'Draft'


def test_week_and_engagement(org_a, make_client, school):
    from academics.models import Exam
    from tests.bugfix.acad_helpers import make_exam, make_subject
    from tests.bugfix.acad_helpers import make_exam_type
    from communications.models import PTMEvent
    exam = make_exam(org_a, section=school['s1'], exam_type=make_exam_type(org_a), subject=make_subject(org_a),
                     exam_date=TODAY + timedelta(days=2))
    make_exam(org_a, section=school['s1'], exam_type=make_exam_type(org_a), subject=make_subject(org_a),
              exam_date=TODAY + timedelta(days=20))
    Holiday.all_objects.create(organization=org_a, name='Fest', date=TODAY + timedelta(days=1))
    Holiday.all_objects.create(organization=org_a, name='Far', date=TODAY + timedelta(days=30))
    PTMEvent.all_objects.create(organization=org_a, name='PTM', date=TODAY + timedelta(days=4),
                                start_time=time(9), end_time=time(12))
    _fee(org_a, school['a1'], school['year'], school['grade'], '700.00', 2)
    # 5 students were created today by the fixture (admission_date 2024) -> 1 new admission
    from academics.models import Student
    Student.all_objects.filter(organization=org_a).update(admission_date=TODAY - timedelta(days=30))
    new = make_student(org_a, school['s1'])
    new.admission_date = TODAY - timedelta(days=2)
    new.save()

    p1 = make_client(org_a, 'parent')
    p2 = make_client(org_a, 'parent')
    link_parent(org_a, p1.profile, school['a1'])
    link_parent(org_a, p2.profile, school['a2'])
    get_user_model().objects.filter(pk=p1.user.pk).update(last_login=timezone.now())

    d = make_client(org_a, 'school_admin').get(URL).data
    w = d['week']
    assert [e['id'] for e in w['exams']] == [str(exam.id)]
    assert [e['title'] for e in w['events']] == ['Fest', 'PTM']
    assert w['fee_due_dates'] == [{'date': (TODAY + timedelta(days=2)).isoformat(), 'count': 1, 'amount': 700.0}]
    assert w['new_admissions'] == 1
    e = d['engagement']
    assert e['parents_total'] == 2 and e['parents_signed_in'] == 1 and e['signed_in_percent'] == 50.0
    assert e['parents_never_signed_in'] == 1


def test_only_own_school(org_a, org_b, make_client, school):
    # same shapes of data in school B must not leak into A's numbers
    year_b = make_year(org_b)
    grade_b = make_grade(year_b)
    sec_b = make_section(grade_b)
    kid_b = make_student(org_b, sec_b)
    _fee(org_b, kid_b, year_b, grade_b, '9999.00', -3)
    Announcement.all_objects.create(organization=org_b, title='B draft', content='c')
    make_leave_type(org_b)
    a = make_client(org_a, 'school_admin').get(URL).data
    assert a['money']['pending_amount'] == 0 and a['money']['top_overdue'] == []
    assert a['attendance']['students']['enrolled'] == 5
    assert {x['key']: x['count'] for x in a['actions']}['announcement_drafts'] == 0
    b = make_client(org_b, 'school_admin').get(URL).data
    assert b['money']['pending_amount'] == 9999.0 and b['attendance']['students']['enrolled'] == 1
    # a school-A admin asking for school B's data via the header is refused, not served
    r = make_client(org_a, 'school_admin', header_org=org_b).get(URL)
    assert r.status_code in (400, 403, 404)


@pytest.mark.parametrize('role', ['parent', 'student', 'school_staff'])
def test_non_admin_forbidden(org_a, make_client, role):
    assert make_client(org_a, role).get(URL).status_code == 403


def test_anonymous_rejected(anon_client):
    assert anon_client.get(URL).status_code in (401, 403)


def test_query_count_ceiling_and_independent_of_size(org_a, make_client, school, django_assert_max_num_queries):
    admin = make_client(org_a, 'school_admin')
    _seed_money(org_a, school, make_client)
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    with django_assert_max_num_queries(44):  # 40 + 4 for the chronic-absence section (report_tools)
        with CaptureQueriesContext(connection) as small:
            assert admin.get(URL).status_code == 200
    base = len(small.captured_queries)
    # more students, fees, drafts must not add queries
    y, g = school['year'], school['grade']
    for _ in range(20):
        st = make_student(org_a, school['s1'])
        _fee(org_a, st, y, g, '150.00', -4, 'daily_fixed', '5')
        Announcement.all_objects.create(organization=org_a, title='d', content='c')
    with django_assert_max_num_queries(base):
        admin.get(URL)
