"""3.1 a-d (group services, queued report jobs of a group_admin) and 3.8d (generic ReportJob.error)."""
from datetime import date

import pytest
from django.core.management import call_command
from django.utils import timezone

from report_tools import jobs
from report_tools.models import ReportJob
from tenants import group_services as svc
from tests.groups.conftest import (  # noqa: F401
    client_for, g1, g1a, g1b, make_group_user, group_client, seed_school,
)

pytestmark = pytest.mark.django_db


def test_dashboard_cache_key_is_stable_across_processes(g1, g1a, g1b):
    import hashlib
    orgs = [g1a, g1b]
    key = svc.dashboard_cache_key(g1, orgs, date(2026, 1, 1))
    assert key == svc.dashboard_cache_key(g1, list(reversed(orgs)), date(2026, 1, 1))
    assert key != svc.dashboard_cache_key(g1, [g1a], date(2026, 1, 1))
    ids = ','.join(sorted(str(o.id) for o in orgs))
    # a pure function of the ids (sha1), not of the interpreter's per-process string hash seed
    assert key.split(':')[2] == hashlib.sha1(ids.encode()).hexdigest()[:16]


def test_my_groups_lists_only_active_schools(g1, g1a, g1b, group_client):
    g1b.is_active = False
    g1b.save()
    c = group_client(g1, 'owner')
    r = c.get('/groups/mine/')
    assert r.status_code == 200, r.content
    schools = r.json()['groups'][0]['schools']
    assert [s['slug'] for s in schools] == ['g1a']
    assert schools[0]['is_active'] is True


def test_group_fee_report_skips_soft_deleted_students(g1, g1a):
    _, _, students = seed_school(g1a, n_students=3)
    type(students[0]).all_objects.filter(pk=students[0].pk).update(deleted_at=timezone.now())
    title, headers, rows = svc.report_fees([g1a])
    assert len(rows) == 2
    assert students[0].admission_number not in {r[1] for r in rows}


def test_queued_job_of_group_admin_runs_in_worker(g1, g1a, g1b, group_client, monkeypatch, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    monkeypatch.setattr(jobs, 'INLINE_MAX_ROWS', 1)   # force the queue; same path as a >500 row job
    seed_school(g1a, n_students=4)
    owner = group_client(g1, 'owner', slug='g1a')
    r = owner.post('/report-tools/absentee/export/', {'format': 'csv', 'filters': {}}, format='json')
    assert r.status_code == 201, r.content
    job = ReportJob.all_objects.get(pk=r.json()['id'])
    assert job.status == ReportJob.QUEUED
    assert job.organization_id == g1a.id and job.acting_group_id == g1.id and job.acting_group_role == 'owner'
    call_command('process_report_jobs', '--no-purge')
    job.refresh_from_db()
    assert job.status == ReportJob.DONE, job.error
    assert job.row_count == 4
    # the worker leaves no group context behind
    from tenants.context import get_group_access
    assert get_group_access() is None


def test_queued_job_fails_cleanly_when_membership_ended(g1, g1a, group_client, monkeypatch, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    monkeypatch.setattr(jobs, 'INLINE_MAX_ROWS', 1)
    seed_school(g1a, n_students=3)
    owner = group_client(g1, 'owner', slug='g1a')
    job_id = owner.post('/report-tools/absentee/export/', {'format': 'csv', 'filters': {}}, format='json').json()['id']
    from tenants.models import GroupMembership
    GroupMembership.objects.filter(user=owner.user).update(is_active=False)
    call_command('process_report_jobs', '--no-purge')
    job = ReportJob.all_objects.get(pk=job_id)
    assert job.status == ReportJob.FAILED and job.error == jobs.FORBIDDEN_ERROR


def test_school_admin_job_is_not_stamped(org_a, make_client, monkeypatch, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    admin = make_client(org_a, 'school_admin')
    r = admin.post('/report-tools/absentee/export/', {'format': 'csv', 'filters': {}}, format='json')
    job = ReportJob.all_objects.get(pk=r.json()['id'])
    assert job.acting_group_id is None and job.acting_group_role == ''


def test_job_error_is_generic_and_detail_is_logged(org_a, make_client, monkeypatch, caplog):
    admin = make_client(org_a, 'school_admin')
    secret = 'OperationalError: no such table secret_table /srv/app/path.py'

    def boom(*a, **k):
        raise RuntimeError(secret)

    monkeypatch.setattr(jobs, '_build', boom)
    import logging
    with caplog.at_level(logging.ERROR):
        r = admin.post('/report-tools/absentee/export/', {'format': 'csv', 'filters': {}}, format='json')
    job = ReportJob.all_objects.get(pk=r.json()['id'])
    assert job.status == ReportJob.FAILED
    assert job.error == jobs.GENERIC_ERROR and 'secret' not in job.error
    assert 'secret' not in str(r.json())
    assert secret in caplog.text  # detail kept server-side
