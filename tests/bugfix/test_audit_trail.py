"""Audit trail: record_audit, automatic model auditing, sign-in events, API, retention."""
import csv
import io
from datetime import timedelta
from unittest import mock

import pytest
from django.apps import apps
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import UserProfile
from tenants import audit
from tenants.audit import audit_batch, audit_suspended, mask_value, record_audit
from tenants.models import AppendOnlyViolation, AuditLog, Organization

from .acad_helpers import make_exam, make_mark, make_section, make_student
from .acad_people_helpers import make_parent, link
from .conftest import PASSWORD

pytestmark = pytest.mark.django_db


def rows(org=None, **kw):
    qs = AuditLog.objects.all()
    if org is not None:
        qs = qs.filter(organization=org)
    return qs.filter(**kw)


# ---- record_audit ---------------------------------------------------------- #
def test_record_audit_masks_secrets_and_stores_only_changes(org_a, make_client):
    admin = make_client(org_a)
    log = record_audit(
        admin.user, org_a, 'update', ('academics.Student', 'abc', 'Stu'),
        before={'password': 'old', 'aadhaar_number': '123412341234', 'city': 'A', 'same': 1},
        after={'password': 'new', 'aadhaar_number': '123412341299', 'city': 'B', 'same': 1,
               'api_token': 'tok'},
    )
    ch = log.changes
    assert ch['before']['city'] == 'A' and ch['after']['city'] == 'B'
    assert 'same' not in ch['after']
    assert ch['after']['password'] == '[redacted]' and ch['after']['api_token'] == '[redacted]'
    assert ch['after']['aadhaar_number'] == '********1299'
    assert '1234123412' not in str(ch)
    assert log.user == admin.profile and log.organization == org_a
    assert mask_value('123456789012') == '********9012' and mask_value('12') == '****'


def test_record_audit_never_raises(org_a, make_client):
    admin = make_client(org_a)
    with mock.patch.object(AuditLog.objects, 'create', side_effect=RuntimeError('db down')):
        assert record_audit(admin.user, org_a, 'x', None) is None
    assert record_audit(object(), org_a, 'x', object(), before=1, after=2) is None


def test_works_without_request(org_a):
    log = record_audit(None, org_a, 'import', ('academics.Student', '', 'summary'), extra={'rows': 5})
    assert log.user is None and log.ip_address is None and log.changes['extra'] == {'rows': 5}


def test_demo_org_skipped(db):
    demo = Organization.objects.create(name='Demo', slug='demo-academy', email='d@example.com')
    assert record_audit(None, demo, 'x', None) is None
    section = make_section(demo)
    make_student(demo, section)
    assert not AuditLog.objects.filter(organization=demo).exists()


def test_suspended_context(org_a):
    with audit_suspended():
        assert record_audit(None, org_a, 'x', None) is None
        make_student(org_a, make_section(org_a))
    assert not rows(org_a).exists()


# ---- append only ----------------------------------------------------------- #
def test_append_only(org_a):
    log = record_audit(None, org_a, 'x', None)
    log.action = 'changed'
    with pytest.raises(AppendOnlyViolation):
        log.save()
    with pytest.raises(AppendOnlyViolation):
        log.delete()
    with pytest.raises(AppendOnlyViolation):
        AuditLog.objects.all().delete()
    with pytest.raises(AppendOnlyViolation):
        AuditLog.objects.all().update(action='z')
    AuditLog.objects.all().delete(_allow_purge=True)
    assert AuditLog.objects.count() == 0


def test_purge_command(org_a):
    old = record_audit(None, org_a, 'old', None)
    new = record_audit(None, org_a, 'new', None)
    AuditLog.objects.filter(pk=old.pk).values  # noqa
    from django.db import connection as c
    with c.cursor() as cur:
        cur.execute('UPDATE tenants_auditlog SET created_at=%s WHERE id=%s',
                    [timezone.now() - timedelta(days=800), old.pk.hex if c.vendor == 'sqlite' else old.pk])
    call_command('purge_audit_log', '--older-than-days', '730')
    assert AuditLog.objects.count() == 2  # dry run
    call_command('purge_audit_log', '--older-than-days', '730', '--yes')
    assert list(AuditLog.objects.values_list('action', flat=True)) == ['new']


# ---- registered models ----------------------------------------------------- #
def test_registry_labels_and_org_paths_resolve():
    for label, entry in audit.REGISTRY.items():
        model = apps.get_model(label)
        if entry.org_path:
            list(model._base_manager.filter(pk=None).values_list(entry.org_path, flat=True))
        else:
            assert model._meta.get_field('organization')
        assert entry.fields(model)


def test_student_create_update_delete(org_a, make_client):
    admin = make_client(org_a)
    section = make_section(org_a)
    audit_before = rows(org_a).count()
    student = make_student(org_a, section)
    created = rows(org_a, model_name='academics.Student', object_id=str(student.pk)).get()
    assert created.action == 'create' and created.changes['after']['first_name'] == student.first_name
    student.city = 'Raipur'
    student.save()
    upd = rows(org_a, action='update', object_id=str(student.pk)).get()
    assert upd.changes == {'before': {'city': 'x'}, 'after': {'city': 'Raipur'}}
    pk = str(student.pk)
    student.delete() if hasattr(student, 'hard_delete') is False else student.hard_delete()
    assert rows(org_a, action='delete', object_id=pk).exists() or rows(org_a, object_id=pk).count() >= 3
    assert rows(org_a).count() > audit_before


def test_parent_and_guardian_link(org_a):
    student = make_student(org_a, make_section(org_a))
    parent = make_parent(org_a)
    sp = link(student, parent, primary=False)
    assert rows(org_a, model_name='academics.Parent').filter(action='create').exists()
    assert rows(org_a, model_name='academics.StudentParent', object_id=str(sp.pk), action='create').exists()
    sp.is_primary = True
    sp.save()
    log = rows(org_a, model_name='academics.StudentParent', action='update').get()
    assert log.changes['after'] == {'is_primary': True} and log.changes['before'] == {'is_primary': False}


def test_userprofile_role_change_only(org_a, org_b, make_client):
    c = make_client(org_a, 'school_staff')
    base = rows(org_a, model_name='accounts.UserProfile').count()
    c.profile.phone = '999'
    c.profile.save()
    assert rows(org_a, model_name='accounts.UserProfile').count() == base  # untracked field
    c.profile.role = 'school_admin'
    c.profile.save()
    log = rows(org_a, model_name='accounts.UserProfile', action='update').get()
    assert log.changes == {'before': {'role': 'school_staff'}, 'after': {'role': 'school_admin'}}
    c.profile.organization = org_b
    c.profile.save()
    assert AuditLog.objects.filter(model_name='accounts.UserProfile', action='update').count() == 2


def test_exam_publish_and_marks(org_a):
    section = make_section(org_a)
    student = make_student(org_a, section)
    exam = make_exam(org_a, section=section)
    mark = make_mark(exam, student, 40)
    mark.marks_obtained = 55
    mark.save()
    log = rows(org_a, model_name='academics.StudentMark', action='update').get()
    assert log.changes['before']['marks_obtained'] == '40.00' and float(log.changes['after']['marks_obtained']) == 55
    exam.is_published = True
    exam.save()
    assert rows(org_a, model_name='academics.Exam', action='publish').exists()


def test_batch_writes_one_summary_row(org_a, make_client):
    admin = make_client(org_a)
    section = make_section(org_a)
    students = [make_student(org_a, section) for _ in range(3)]
    base = rows(org_a).count()
    with audit_batch(admin.user, 'test batch'):
        for s in students:
            s.city = 'Z'
            s.save()
    new = rows(org_a).count() - base
    assert new == 1
    summary = rows(org_a, action='bulk').get()
    assert summary.changes['extra']['counts'] == {'academics.Student:update': 3}


def test_write_cost_at_most_two_extra_queries(org_a):
    student = make_student(org_a, make_section(org_a))
    student.city = 'Y'
    with CaptureQueriesContext(connection) as with_audit:
        student.save()
    with audit_suspended():
        student.city = 'W'
        with CaptureQueriesContext(connection) as without:
            student.save()
    assert len(with_audit) - len(without) <= 2


# ---- request metadata ------------------------------------------------------ #
def test_request_context_captured_via_api(org_a, make_client):
    admin = make_client(org_a)
    student = make_student(org_a, make_section(org_a))
    resp = admin.patch(f'/academics/students/{student.pk}/', {'city': 'Via API'}, format='json',
                       REMOTE_ADDR='10.1.2.3', HTTP_USER_AGENT='pytest-agent', HTTP_X_REQUEST_ID='req-123')
    assert resp.status_code == 200, resp.content
    log = rows(org_a, action='update', object_id=str(student.pk)).get()
    assert log.user == admin.profile and log.ip_address == '10.1.2.3'
    assert log.user_agent == 'pytest-agent' and log.request_id == 'req-123'


def test_forwarded_for_only_when_trusted(settings, rf):
    req = rf.get('/', REMOTE_ADDR='10.0.0.1', HTTP_X_FORWARDED_FOR='1.2.3.4, 10.0.0.1')
    assert audit.get_client_ip(req) == '10.0.0.1'
    settings.AUDIT_TRUST_X_FORWARDED_FOR = True
    assert audit.get_client_ip(req) == '1.2.3.4'


# ---- sign-in events -------------------------------------------------------- #
def test_login_success_failure_logout_and_lockout(org_a, make_client, settings):
    admin = make_client(org_a)
    name = admin.user.username
    anon = APIClient()
    r = anon.post('/auth/login/', {'username': name, 'password': PASSWORD}, format='json', REMOTE_ADDR='9.9.9.9')
    assert r.status_code == 200, r.content
    login = rows(action='login').get()
    assert login.user == admin.profile and login.ip_address == '9.9.9.9'

    r = anon.post('/auth/logout/', {'refresh': r.data['refresh']}, format='json')
    assert r.status_code == 200
    assert rows(action='logout', user=admin.profile).exists()

    r = anon.post('/auth/login/', {'username': name, 'password': 'wrong'}, format='json')
    assert r.status_code == 400
    failed = rows(action='login_failed').get()
    assert failed.user == admin.profile and failed.changes['extra']['username'] == name
    assert 'wrong' not in str(failed.changes)

    anon.post('/auth/login/', {'username': 'ghost', 'password': 'x'}, format='json')
    ghost = rows(action='login_failed', user__isnull=True).get()
    assert ghost.object_repr == 'ghost'

    from django.core.cache import cache
    cache.clear()
    for _ in range(settings.LOGIN_MAX_FAILURES):
        anon.post('/auth/login/', {'username': 'lockme', 'password': 'x'}, format='json')
    before = rows(action='login_failed', object_repr='lockme').count()
    r = anon.post('/auth/login/', {'username': 'lockme', 'password': 'x'}, format='json')
    assert r.status_code == 429
    assert rows(action='login_failed', object_repr='lockme').count() == before + 1
    assert rows(action='login_failed', changes__extra__reason='locked_out_or_rate_limited').exists()


def test_password_change_recorded(org_a, make_client):
    c = make_client(org_a, 'school_staff')
    r = c.post('/auth/password/change/', {'old_password': PASSWORD, 'new_password1': 'N3w!pass-word9',
                                          'new_password2': 'N3w!pass-word9'}, format='json')
    assert r.status_code == 200, r.content
    log = rows(action='password_change').get()
    assert log.user == c.profile and 'N3w' not in str(log.changes)


# ---- API ------------------------------------------------------------------- #
def _seed_logs(org_a, org_b):
    record_audit(None, org_a, 'update', ('academics.Student', 'S1', 'Alice'), before={'a': 1}, after={'a': 2})
    record_audit(None, org_a, 'create', ('fees.FeePayment', 'P1', 'Pay 1'), after={'amount': 5})
    record_audit(None, org_b, 'update', ('academics.Student', 'S9', 'Bob'), before={'a': 1}, after={'a': 2})


def test_list_filters_detail_and_isolation(org_a, org_b, make_client):
    _seed_logs(org_a, org_b)
    admin = make_client(org_a)
    r = admin.get('/tenants/audit-log/')
    assert r.status_code == 200
    reprs = {x['object_repr'] for x in r.data['results']}
    assert 'Bob' not in reprs and {'Alice', 'Pay 1'} <= reprs
    assert {x['object_repr'] for x in admin.get('/tenants/audit-log/?action=create').data['results']} >= {'Pay 1'}
    assert [x['object_repr'] for x in admin.get('/tenants/audit-log/?object_type=academics.Student').data['results']
            if x['object_type'] == 'academics.Student'] == ['Alice']
    assert admin.get('/tenants/audit-log/?object_id=P1').data['count'] == 1
    assert admin.get('/tenants/audit-log/?search=alice').data['count'] == 1
    tomorrow = (timezone.now() + timedelta(days=2)).date().isoformat()
    assert admin.get(f'/tenants/audit-log/?date_from={tomorrow}').data['count'] == 0
    assert admin.get('/tenants/audit-log/?date_from=junk').status_code == 400
    one = admin.get('/tenants/audit-log/?search=alice').data['results'][0]
    d = admin.get(f"/tenants/audit-log/{one['id']}/")
    assert d.status_code == 200 and d.data['changes']['after'] == {'a': 2}
    other = AuditLog.objects.get(object_repr='Bob')
    assert admin.get(f'/tenants/audit-log/{other.pk}/').status_code == 404


def test_role_matrix(org_a, org_b, make_client):
    _seed_logs(org_a, org_b)
    for role in ('school_staff', 'parent', 'student'):
        assert make_client(org_a, role).get('/tenants/audit-log/').status_code == 403
    assert APIClient().get('/tenants/audit-log/').status_code == 401
    sa = make_client(org_a, 'super_admin', header_org=org_b)
    assert {x['object_repr'] for x in sa.get('/tenants/audit-log/').data['results']} == {'Bob'}


def test_csv_export_and_cap(org_a, org_b, make_client):
    _seed_logs(org_a, org_b)
    admin = make_client(org_a)
    r = admin.get('/tenants/audit-log/?format=csv')
    assert r.status_code == 200 and r['Content-Type'].startswith('text/csv')
    table = list(csv.reader(io.StringIO(r.content.decode())))
    assert table[0][0] == 'time'
    assert {row[5] for row in table[1:]} >= {'Alice', 'Pay 1'}
    with mock.patch('tenants.audit_views.CSV_MAX_ROWS', 1):
        r = admin.get('/tenants/audit-log/?format=csv')
    assert r.status_code == 400 and 'Too many rows' in str(r.data)


def test_login_history(org_a, org_b, make_client):
    admin = make_client(org_a)
    staff = make_client(org_a, 'school_staff')
    other_staff = make_client(org_a, 'school_staff')
    outsider = make_client(org_b, 'school_staff')
    for _ in range(2):
        APIClient().post('/auth/login/', {'username': staff.user.username, 'password': PASSWORD}, format='json')
    APIClient().post('/auth/login/', {'username': staff.user.username, 'password': 'bad'}, format='json')
    r = admin.get(f'/accounts/users/{staff.user.pk}/login-history/')
    assert r.status_code == 200
    assert sorted(x['action'] for x in r.data) == ['login', 'login', 'login_failed']
    assert staff.get(f'/accounts/users/{staff.user.pk}/login-history/').status_code == 200
    assert other_staff.get(f'/accounts/users/{staff.user.pk}/login-history/').status_code == 403
    assert admin.get(f'/accounts/users/{outsider.user.pk}/login-history/').status_code == 404
