"""Reports: additive fields, server-side export, exam publish notifications (web contract drift fix)."""
import io
from datetime import date

import pytest

from academics.models import Attendance
from notifications.models import Notification
from tests.bugfix.acad_helpers import make_exam, make_grade, make_section, make_student, make_year
from tests.bugfix.money_helpers import link_parent, make_fee

R = '/reports/'


@pytest.fixture
def klass(org_a):
    year = make_year(org_a, current=True)
    section = make_section(org_a, make_grade(org_a, year))
    return section, make_student(org_a, section), make_student(org_a, section, roll='2')


def test_enrollment_summary_has_gender_and_trend(org_a, make_client, klass):
    c = make_client(org_a, 'school_admin')
    r = c.get(R + 'student-reports/enrollment_summary/')
    assert r.status_code == 200, r.data
    row = r.data['results'][0]
    assert row['male'] == 2
    assert r.data['gender_distribution']['male'] == 2
    assert 'trend_data' in r.data and 'new_admissions' in r.data and 'transfers_out' in r.data


def test_monthly_summary_daily_breakdown(org_a, make_client, klass):
    section, s1, s2 = klass
    today = date.today()
    Attendance.objects.create(student=s1, section=section, academic_year=section.academic_year, date=today, status='present')
    Attendance.objects.create(student=s2, section=section, academic_year=section.academic_year, date=today, status='absent')
    r = make_client(org_a, 'school_staff').get(R + 'attendance-reports/monthly_summary/')
    assert r.status_code == 200, r.data
    assert r.data['working_days'] == 1
    assert r.data['daily_breakdown'][0]['present'] == 1
    assert r.data['trends']['best_day'] == today.isoformat()


def test_low_attendance_has_parent_contact(org_a, make_client, klass):
    section, s1, _ = klass
    Attendance.objects.create(student=s1, section=section, academic_year=section.academic_year, date=date.today(), status='absent')
    parent_client = make_client(org_a, 'parent')
    link_parent(org_a, parent_client.profile, s1)
    r = make_client(org_a, 'school_admin').get(R + 'attendance-reports/low_attendance_alerts/')
    assert r.status_code == 200, r.data
    alert = [a for a in r.data['results'] if a['student_id'] == str(s1.id)][0]
    assert 'parent_contact' in alert


def test_fee_collection_breakdowns_and_student_profile(org_a, make_client, klass):
    section, s1, _ = klass
    make_fee(org_a, s1)
    c = make_client(org_a, 'school_admin')
    r = c.get(R + 'fee-reports/collection_summary/')
    assert r.status_code == 200, r.data
    assert r.data['category_breakdown'] and r.data['grade_breakdown']
    p = c.get(R + f'student-reports/{s1.id}/student_profile/')
    assert p.status_code == 200
    assert 'overdue_amount' in p.data['fee_summary'] and 'rank' in p.data['academic_summary']
    assert 'late_days' in p.data['attendance_summary']


def test_admin_dashboard_extras(org_a, make_client, klass):
    r = make_client(org_a, 'school_admin').get(R + 'dashboard/admin_dashboard/')
    assert r.status_code == 200, r.data
    for key in ('today_present', 'today_absent', 'today_late', 'recent_activities', 'upcoming_events'):
        assert key in r.data
    assert any(a['type'] == 'admission' for a in r.data['recent_activities'])


@pytest.mark.parametrize('fmt,magic', [('pdf', b'%PDF'), ('excel', b'PK'), ('csv', b'admission_number')])
def test_export_student_report(org_a, make_client, klass, fmt, magic):
    r = make_client(org_a, 'school_staff').post(
        R + 'export/', {'report_type': 'student', 'format': fmt, 'filters': {}}, format='json')
    assert r.status_code == 200, getattr(r, 'data', r.content)
    assert r.content.startswith(magic)
    assert 'attachment' in r['Content-Disposition']


def test_export_roles_and_tenant(org_a, org_b, make_client, klass):
    body = {'report_type': 'student', 'format': 'csv', 'filters': {}}
    for role in ('parent', 'student'):
        assert make_client(org_a, role).post(R + 'export/', body, format='json').status_code == 403
    # staff may not export fee reports
    assert make_client(org_a, 'school_staff').post(
        R + 'export/', {'report_type': 'fee', 'format': 'csv'}, format='json').status_code == 403
    # other school's admin sees none of school A's students
    r = make_client(org_b, 'school_admin').post(R + 'export/', body, format='json')
    assert r.status_code == 200 and b'ADM' not in r.content
    assert make_client(org_a, 'school_admin').post(
        R + 'export/', {'report_type': 'academic', 'format': 'csv'}, format='json').status_code == 400
    assert make_client(org_a, 'school_admin').post(
        R + 'export/', {'report_type': 'student', 'format': 'doc'}, format='json').status_code == 400


def test_publish_notifies_parents_only_when_asked(org_a, org_b, make_client, klass):
    section, s1, _ = klass
    parent = make_client(org_a, 'parent')
    link_parent(org_a, parent.profile, s1)
    exam = make_exam(org_a, section)
    admin = make_client(org_a, 'school_admin')
    r = admin.post(f'/academics/exams/{exam.id}/publish/', {}, format='json')
    assert r.status_code == 200 and r.data['notifications_sent'] == 0
    exam2 = make_exam(org_a, section)
    r = admin.post(f'/academics/exams/{exam2.id}/publish/', {'notify_parents': True}, format='json')
    assert r.data['notifications_sent'] == 1
    assert Notification.objects.filter(user=parent.user, event_type='exam_results_published').count() == 1
    # another school's admin cannot publish this exam
    assert make_client(org_b, 'school_admin').post(
        f'/academics/exams/{exam2.id}/publish/', {}, format='json').status_code == 404


def test_fee_report_rows_do_not_crash(org_a, make_client, klass):
    """pending/defaulters/payment_history used a non-existent FeeStructure.category (500 once rows existed)."""
    section, s1, _ = klass
    fee = make_fee(org_a, s1)
    fee.status = 'overdue'
    fee.due_date = date(2020, 1, 1)
    fee.save()
    c = make_client(org_a, 'school_admin')
    pending = c.get(R + 'fee-reports/pending_fees/')
    assert pending.status_code == 200 and pending.data['results'][0]['fee_category'] == 'Tuition'
    assert pending.data['results'][0]['student_id'] == str(s1.id)
    d = c.get(R + 'fee-reports/defaulters_list/')
    assert d.status_code == 200 and d.data['results'][0]['days_overdue'] > 0
    assert c.get(R + 'fee-reports/payment_history/').status_code == 200
    ex = c.post(R + 'export/', {'report_type': 'fee', 'format': 'excel'}, format='json')
    assert ex.status_code == 200 and ex.content.startswith(b'PK')
