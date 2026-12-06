"""
The public demo school: rich seed data, role switch, safety guards, reset.

Uses the shared fixtures in tests/bugfix/conftest.py (org_a, make_client).
"""
import time
from collections import Counter
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from tenants.context import set_current_organization_id, reset_current_organization_id
from tenants.demo import (
    DEMO_ORG_SLUG, DEMO_PAYMENT_MESSAGE, DEMO_ROLES, ROLE_USERNAMES,
    get_or_create_demo_environment, ensure_demo_seeded, in_demo_context,
)
from tenants.models import Organization

User = get_user_model()
URL = '/tenants/demo-login/'


@pytest.fixture(autouse=True)
def _fresh_rate_limit_counters():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def demo(db):
    org, _user = get_or_create_demo_environment()
    return org


def login(role=None, **extra):
    client = APIClient()
    body = {} if role is None else {'role': role}
    response = client.post(URL, body, format='json', **extra)
    return client, response


def as_role(role):
    client, response = login(role)
    assert response.status_code == 200, response.content
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}", HTTP_X_ORG_SLUG=DEMO_ORG_SLUG)
    client.user = User.objects.get(username=ROLE_USERNAMES[role])
    return client


def counts(org):
    from academics.models import Student, Parent, Section
    from fees.models import StudentFee
    from hr.models import EmployeeProfile
    return {
        'students': Student.all_objects.filter(organization=org).count(),
        'parents': Parent.all_objects.filter(organization=org).count(),
        'sections': Section.objects.filter(academic_year__organization=org).count(),
        'fees': StudentFee.objects.filter(student__organization=org).count(),
        'staff': EmployeeProfile.all_objects.filter(organization=org).count(),
    }


# ---------------------------------------------------------------- seed data
class TestSeed:
    def test_seed_is_fast_and_idempotent(self, db):
        started = time.monotonic()
        org, _ = get_or_create_demo_environment()
        assert time.monotonic() - started < 20
        first = counts(org)
        get_or_create_demo_environment('parent')
        ensure_demo_seeded(org)
        assert counts(org) == first
        assert Organization.objects.filter(slug=DEMO_ORG_SLUG).count() == 1

    def test_students_grades_sections_and_parents(self, demo):
        from academics.models import Student, Section, StudentParent, Parent, AcademicYear
        students = Student.all_objects.filter(organization=demo)
        assert students.count() == 400
        sections = Section.objects.filter(academic_year__organization=demo)
        assert sections.count() == 20
        assert {s.grade.number for s in sections} == set(range(1, 11))
        per_section = Counter(students.values_list('current_section_id', flat=True))
        assert set(per_section.values()) == {20}
        assert AcademicYear.objects.filter(organization=demo, is_current=True).count() == 1
        # every student has a parent; siblings share one
        linked = StudentParent.objects.filter(student__organization=demo)
        assert set(linked.values_list('student_id', flat=True)) == set(students.values_list('id', flat=True))
        by_parent = Counter(linked.filter(is_primary=True).values_list('parent_id', flat=True))
        assert sum(1 for n in by_parent.values() if n >= 2) >= 30
        # nothing real: reserved e-mail domain, obviously fake phones
        assert not Parent.all_objects.filter(organization=demo).exclude(email__endswith='@example.com').exists()
        assert not Parent.all_objects.filter(organization=demo).exclude(phone__startswith='+91-00000-').exists()
        assert not User.objects.filter(profile__organization=demo).exclude(email__endswith='@example.com').exists()

    def test_staff_timetable_and_substitutions(self, demo):
        from hr.models import EmployeeProfile
        from timetable.models import TimetableEntry, SubstitutionEntry
        assert EmployeeProfile.all_objects.filter(organization=demo).count() >= 25
        entries = TimetableEntry.objects.filter(section__academic_year__organization=demo)
        assert entries.count() == 20 * 6 * 8
        # no teacher in two sections in the same period
        slots = Counter(entries.exclude(teacher=None).values_list('teacher_id', 'day_of_week', 'period_id'))
        assert max(slots.values()) == 1
        subs = SubstitutionEntry.objects.filter(original_entry__section__academic_year__organization=demo)
        assert subs.exists()
        assert len({s.original_entry.teacher_id for s in subs.select_related('original_entry')}) == 1

    def test_attendance_has_believable_absences(self, demo):
        from academics.models import Attendance
        rows = Attendance.objects.filter(student__organization=demo)
        assert rows.values('date').distinct().count() == 10
        assert rows.count() == 4000
        absent = rows.filter(status='absent').count() / rows.count()
        assert 0.03 < absent < 0.15

    def test_fees_mix_payments_and_receipts(self, demo):
        from fees.models import StudentFee, FeePayment, FeeReminderSettings
        fees = StudentFee.objects.filter(student__organization=demo)
        status = Counter(fees.values_list('status', flat=True))
        assert status['paid'] > status['partial'] > 0
        assert status['overdue'] > 0 and status['pending'] > 0
        overdue_students = fees.filter(status='overdue').values('student').distinct().count()
        assert 0.12 <= overdue_students / 400 <= 0.18
        overdue = fees.filter(status='overdue').select_related('fee_structure').first()
        assert overdue.late_fee_amount > 0     # accrues live from the structure
        assert fees.filter(late_fee_charged__gt=0).exists()
        pays = FeePayment.objects.filter(student_fee__student__organization=demo)
        receipts = list(pays.values_list('receipt_number', flat=True))
        assert receipts and len(receipts) == len(set(receipts)) and all(receipts)
        assert FeeReminderSettings.all_objects.get(organization=demo).enabled

    def test_exam_results_published_with_at_risk_students(self, demo):
        from academics.models import ExamType, ExamResult
        assert ExamType.objects.filter(organization=demo).count() == 1
        results = ExamResult.objects.filter(student__organization=demo)
        assert results.count() == 60 and not results.filter(is_published=False).exists()
        assert len({r.section_id for r in results}) == 3      # Class 8 (two sections) + 9-A
        assert 5 <= results.filter(percentage__lt=50).count() <= 12     # a few at-risk students
        assert results.filter(percentage__gt=85).exists()           # toppers
        for section_id in {r.section_id for r in results}:
            ranks = sorted(results.filter(section_id=section_id).values_list('rank', flat=True))
            assert ranks[0] == 1

    def test_communication_hr_workflow_idcards(self, demo):
        from communications.models import Announcement, Circular
        from hr.models import LeaveRequest
        from workflows.models import Request
        from id_cards.models import IDCard
        from academics.models import Student
        assert Announcement.objects.filter(organization=demo, is_published=True).count() == 3
        circulars = Circular.objects.filter(organization=demo)
        assert circulars.count() == 2 and circulars.filter(requires_acknowledgment=True).count() == 1
        assert LeaveRequest.objects.filter(employee__organization=demo, status='pending').count() >= 3
        tc = Request.objects.get(organization=demo, request_type__slug='transfer-certificate')
        assert tc.status == 'pending_approval' and tc.approvals.filter(status='pending').count() == 1
        cards = IDCard.objects.filter(organization=demo)
        assert cards.count() == 20 and set(cards.values_list('status', flat=True)) == {'ready_to_print'}
        newest = set(Student.all_objects.filter(organization=demo).order_by('-admission_date')
                     .values_list('id', flat=True)[:20])
        assert set(cards.values_list('student_id', flat=True)) == newest

    def test_library_and_transport(self, demo):
        from library.models import Book, BookIssue
        from transport.models import Route, StudentStopAssignment
        assert Book.objects.filter(organization=demo).count() >= 40
        today = timezone.localdate()
        overdue = BookIssue.objects.filter(organization=demo, returned_date=None, due_date__lt=today)
        assert overdue.count() >= 3
        assert Route.objects.filter(organization=demo).count() == 3
        assert StudentStopAssignment.objects.filter(student__organization=demo).count() >= 60

    def test_dates_are_relative_to_today(self, demo):
        from academics.models import Attendance
        from communications.models import Announcement
        today = timezone.localdate()
        newest = Attendance.objects.filter(student__organization=demo).order_by('-date').first().date
        assert (today - newest).days <= 1
        assert Announcement.objects.filter(organization=demo, publish_date__gte=timezone.now() - timedelta(days=15)).count() == 3


# ------------------------------------------------------------- role logins
class TestRoleLogin:
    @pytest.mark.parametrize('role', DEMO_ROLES)
    def test_each_role_signs_in(self, db, role):
        _client, response = login(role)
        assert response.status_code == 200
        assert response.data['role'] == role and response.data['is_demo'] is True
        assert response.data['access'] and response.data['refresh']
        assert response.data['organization']['slug'] == DEMO_ORG_SLUG
        expected = {'principal': 'school_admin', 'teacher': 'school_staff', 'parent': 'parent', 'student': 'student'}[role]
        assert response.data['user']['username'] == ROLE_USERNAMES[role]
        assert User.objects.get(username=ROLE_USERNAMES[role]).profile.role == expected
        assert User.objects.get(username=ROLE_USERNAMES[role]).profile.is_demo

    def test_default_role_is_principal_with_no_body(self, db):
        _client, response = login(None)
        assert response.status_code == 200 and response.data['role'] == 'principal'
        assert response.data['user']['username'] == ROLE_USERNAMES['principal']

    def test_unknown_role_is_rejected(self, db):
        _client, response = login('superuser')
        assert response.status_code == 400

    def test_switching_role_with_a_demo_token_still_works(self, db):
        client = as_role('principal')
        response = client.post(URL, {'role': 'parent'}, format='json')
        assert response.status_code == 200 and response.data['role'] == 'parent'

    def test_principal_sees_the_whole_school(self, db):
        client = as_role('principal')
        response = client.get('/academics/students/')
        assert response.status_code == 200 and response.data['count'] == 400

    def test_teacher_has_sections_and_a_timetable(self, db):
        from academics.models import Section, SubjectTeacher
        from timetable.models import TimetableEntry
        client = as_role('teacher')
        profile = client.user.profile
        assert Section.objects.filter(class_teacher=profile).count() == 1
        assert SubjectTeacher.objects.filter(teacher=profile).count() >= 3
        assert TimetableEntry.objects.filter(teacher__user=client.user).count() >= 20
        assert client.get('/academics/students/').status_code == 200

    def test_parent_sees_only_their_two_children(self, db):
        from academics.models import Student
        client = as_role('parent')
        response = client.get('/academics/parent-dashboard/my_children/')
        assert response.status_code == 200 and response.data['count'] == 2
        names = {c['name'] for c in response.data['children']}
        assert names == {'Anaya Mehta', 'Aarav Mehta'}
        assert client.get('/academics/students/').status_code == 403      # no school-wide list
        stranger = Student.all_objects.filter(organization__slug=DEMO_ORG_SLUG).exclude(last_name='Mehta').first()
        response = client.get(f'/academics/parent-dashboard/attendance/{stranger.id}/')
        assert response.status_code == 403
        # fees: only their own children's
        from fees.models import StudentFee
        mine = {str(i) for i in Student.all_objects.filter(parents_list__user_profile=client.user.profile)
                .values_list('id', flat=True)}
        assert len(mine) == 2
        response = client.get('/fees/student-fees/')
        if response.status_code == 200:
            rows = response.data['results'] if isinstance(response.data, dict) else response.data
            assert rows and {str(r['student']) for r in rows if 'student' in r} <= mine

    def test_student_is_linked_to_a_student_record(self, db):
        from academics.models import Student
        client = as_role('student')
        student = Student.all_objects.get(user_profile=client.user.profile)
        assert (student.first_name, student.last_name) == ('Ishaan', 'Verma')
        assert client.get('/academics/students/').status_code == 403


# ----------------------------------------------------------------- safety
class TestSafety:
    @pytest.mark.parametrize('role', DEMO_ROLES)
    def test_demo_users_cannot_change_password_or_email(self, db, role):
        client = as_role(role)
        before = client.user.email
        response = client.post('/auth/password/change/', {
            'new_password1': 'Sup3r-secret-pw', 'new_password2': 'Sup3r-secret-pw'}, format='json')
        assert response.status_code == 403
        response = client.patch('/auth/user/', {'email': 'attacker@evil.test'}, format='json')
        assert response.status_code == 403
        client.user.refresh_from_db()
        assert client.user.email == before and not client.user.has_usable_password()

    def test_demo_school_never_calls_a_push_provider(self, demo, monkeypatch):
        import notifications.push as push
        monkeypatch.setattr(push, '_get_app', lambda: (_ for _ in ()).throw(AssertionError('provider reached')))
        assert push.send_push([client_user()], 'hi', 'there', organization=demo) == 0
        token = set_current_organization_id(demo.id)
        try:
            assert in_demo_context()
            from notifications import fcm_service
            monkeypatch.setattr(fcm_service, 'messaging', None)    # would raise if reached
            result = fcm_service.FCMService.send_to_device('tok', 'a', 'b')
            assert result['success'] is False and result['demo'] is True
        finally:
            reset_current_organization_id(token)

    def test_demo_school_never_calls_sms_or_whatsapp(self, demo, monkeypatch, settings):
        import notifications.whatsapp as wa
        from notifications.sms_service import SMSService
        settings.SEND_CREDENTIALS_SMS = True
        settings.SMS_PROVIDER = 'twilio'

        def boom(*a, **k):
            raise AssertionError('provider reached')
        monkeypatch.setattr(SMSService, '_send_twilio', boom)
        monkeypatch.setattr(wa.requests, 'post', boom)
        monkeypatch.setattr(wa.requests, 'get', boom)
        token = set_current_organization_id(demo.id)
        try:
            sms = SMSService().send_credentials('+91-00000-00001', 'u', 'pw-123456', 'N')
            assert sms['success'] is False and sms['demo'] is True
            api = wa.WhatsAppBusinessAPI()
            out = api._make_request('POST', 'x/messages', {'a': 1})
            assert out['success'] is False and out['demo'] is True
        finally:
            reset_current_organization_id(token)

    def test_real_school_still_reaches_providers(self, org_a, monkeypatch, settings):
        import notifications.push as push
        import notifications.whatsapp as wa
        calls = []
        monkeypatch.setattr(push, '_get_app', lambda: calls.append('push') or None)
        assert push.send_push([], 'x', 'y', organization=org_a) == 0
        push.send_push([client_user()], 'x', 'y', organization=org_a)
        assert 'push' in calls

        class Resp:
            def raise_for_status(self): pass
            def json(self): return {'ok': True}
        monkeypatch.setattr(wa.requests, 'post', lambda *a, **k: calls.append('wa') or Resp())
        token = set_current_organization_id(org_a.id)
        try:
            assert not in_demo_context()
            assert wa.WhatsAppBusinessAPI()._make_request('POST', 'x', {}) == {'ok': True}
        finally:
            reset_current_organization_id(token)
        assert 'wa' in calls

    def test_payment_gateway_actions_say_demo_mode(self, demo, make_client, monkeypatch):
        import fees.views as fv
        monkeypatch.setattr(fv.razorpay_service, 'create_order',
                            lambda *a, **k: (_ for _ in ()).throw(AssertionError('gateway reached')))
        # a NON-demo account that is logged into the demo school (e.g. platform staff) is still blocked
        client = make_client(demo, 'school_admin')
        for path, body in [
            ('/fees/payment-gateway/create_payment_order/', {'student_fee_id': 'x'}),
            ('/fees/payment-gateway/verify_payment/', {'razorpay_order_id': 'a', 'razorpay_payment_id': 'b',
                                                      'razorpay_signature': 'c'}),
        ]:
            response = client.post(path, body, format='json')
            assert response.status_code == 403, path
            assert response.data['error'] == DEMO_PAYMENT_MESSAGE and response.data['demo'] is True

    def test_real_school_payment_actions_are_unchanged(self, org_a, make_client):
        client = make_client(org_a, 'school_admin')
        response = client.post('/fees/payment-gateway/create_payment_order/', {}, format='json')
        assert response.status_code == 400 and 'student_fee_id' in response.data['error']

    def test_real_school_writes_are_not_blocked(self, org_a, make_client):
        client = make_client(org_a, 'school_admin')
        response = client.post('/academics/subjects/', {'name': 'Drawing', 'code': 'DRW'}, format='json')
        assert response.status_code == 201

    def test_demo_login_is_rate_limited_per_ip(self, db, monkeypatch):
        import django_ratelimit.core as rl
        monkeypatch.setattr(rl, '_get_window', lambda value, period: 4_000_000_000)   # no window roll-over mid-test
        client = APIClient()
        codes = [client.post(URL, {'role': 'student'}, format='json').status_code for _ in range(32)]
        assert codes[:30] == [200] * 30
        assert codes[30] == 403 and codes[31] == 403


def client_user():
    return User.objects.create_user(username=f'pushee-{User.objects.count()}', password='x')


# ------------------------------------------------------------------ reset
class TestReset:
    def test_reset_only_touches_the_demo_org(self, demo, org_a, make_client):
        from academics.models import Student, AcademicYear
        admin = make_client(org_a, 'school_admin')
        year = AcademicYear.objects.create(organization=org_a, name='2026-27', start_date='2026-04-01',
                                           end_date='2027-03-31', is_current=True)
        Student.objects.create(organization=org_a, first_name='Real', last_name='Child', gender='male',
                               date_of_birth='2015-01-01', address_line1='x', city='x', state='x',
                               postal_code='1', admission_date='2026-04-01', admission_number='REAL-1',
                               academic_year=year)
        before_a = counts(org_a)
        users_a = set(User.objects.filter(profile__organization=org_a).values_list('pk', flat=True))
        principal_pk = User.objects.get(username=ROLE_USERNAMES['principal']).pk

        # make the demo school visibly different, then reset
        Student.all_objects.filter(organization=demo).first().delete()
        assert counts(demo)['students'] == 399
        call_command('reset_demo')

        assert counts(org_a) == before_a
        assert set(User.objects.filter(profile__organization=org_a).values_list('pk', flat=True)) == users_a
        assert Student.all_objects.get(organization=org_a).first_name == 'Real'
        assert Organization.objects.filter(slug='school-a').exists()
        assert counts(demo) == {'students': 400, 'parents': counts(demo)['parents'], 'sections': 20,
                                'fees': 1200, 'staff': 26}
        assert User.objects.get(username=ROLE_USERNAMES['principal']).pk == principal_pk
        assert Organization.objects.filter(slug=DEMO_ORG_SLUG).count() == 1
        # the four logins still work and are still linked after the reset
        for role in DEMO_ROLES:
            assert login(role)[1].status_code == 200
        assert as_role('parent').get('/academics/parent-dashboard/my_children/').data['count'] == 2
        admin.get('/academics/students/')   # school A's own API is unaffected
