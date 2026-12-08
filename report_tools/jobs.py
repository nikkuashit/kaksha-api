"""
Report queue: create, run and expire ReportJobs.

Small jobs (<= INLINE_MAX_ROWS estimated rows) run inline in the request. Bigger ones stay
`queued` until `python manage.py process_report_jobs` picks them up (cron it; shared hosting has
no Celery/Redis). A job re-checks the requester's role when it runs.
"""
import logging
from contextlib import contextmanager
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from . import absence, listdef, renderers
from .models import ReportJob

logger = logging.getLogger(__name__)
INLINE_MAX_ROWS = 500
STALE_RUNNING_MINUTES = 30
MAX_ATTEMPTS = 3


def estimate_rows(org, job_kind, params):
    if job_kind == ReportJob.KIND_CUSTOM_LIST:
        return listdef.count(org, params)
    p = absence.resolve_params(org, _absence_raw(params))
    return absence.students_in_scope(org, p).count()


def _absence_raw(params):
    return {k: v for k, v in params.items() if v is not None}


def _build(job, org, user):
    """-> (title, headers, rows). Raises on forbidden / invalid input."""
    if job.kind == ReportJob.KIND_CUSTOM_LIST:
        d = listdef.validate_definition(user, job.params.get('entity'), job.params.get('columns'),
                                        job.params.get('filters'))
        headers, rows, _ = listdef.run(org, d)
        return job.title or listdef.title_for(d), headers, rows
    from accounts.permissions import is_staff_or_admin
    if not is_staff_or_admin(user):
        raise PermissionError('Not allowed')
    p = absence.resolve_params(org, _absence_raw(job.params))
    return absence.export_table(org, p)


GENERIC_ERROR = 'The export could not be completed. Please try again, or contact support if it keeps failing.'
FORBIDDEN_ERROR = 'You are not allowed to run this report.'


def stamp_acting(job, user):
    """Remember the group context the requester is acting in (None for ordinary users)."""
    from accounts.permissions import get_group_access_for
    access = get_group_access_for(user)
    job.acting_group_id = access.group_id if access is not None else None
    job.acting_group_role = access.role if access is not None else ''


@contextmanager
def acting_context(job):
    """Re-establish, for a background run, the GroupAccess the requester had when the job was queued.

    Re-checks that the membership is still active; otherwise the job fails as forbidden."""
    if not job.acting_group_id:
        yield
        return
    from tenants.context import GroupAccess, reset_group_access, set_group_access
    from tenants.models import GroupMembership
    org = job.organization
    still_member = (org.group_id == job.acting_group_id and GroupMembership.objects.filter(
        user_id=job.requested_by_id, group_id=job.acting_group_id, is_active=True, group__is_active=True).exists())
    if not still_member:
        raise PermissionError('Group access ended')
    token = set_group_access(GroupAccess(user_id=job.requested_by_id, organization_id=job.organization_id,
                                         group_id=job.acting_group_id, role=job.acting_group_role or 'viewer'))
    try:
        yield
    finally:
        reset_group_access(token)


def run_job(job):
    """Execute one job now. Never raises; stores the outcome on the job."""
    job.status = ReportJob.RUNNING
    job.started_at = timezone.now()
    job.attempts += 1
    job.error = ''
    job.save(update_fields=['status', 'started_at', 'attempts', 'error'])
    try:
        org = job.organization
        user = job.requested_by
        with acting_context(job):
            title, headers, rows = _build(job, org, user)
        content = renderers.render(job.file_format, title, headers, rows, job.watermark)
        ext = renderers.CONTENT[job.file_format][1]
        slug = ''.join(ch if ch.isalnum() else '-' for ch in title.lower())[:40].strip('-') or 'report'
        job.title = title
        job.row_count = len(rows)
        job.file.save(f'{slug}.{ext}', ContentFile(content), save=False)
        job.status = ReportJob.DONE
        job.set_expiry()
    except Exception as exc:  # noqa: BLE001 - record any failure on the job
        logger.exception('report job %s failed', job.pk)
        job.status = ReportJob.FAILED
        # never hand str(exc) to the user (SQL, paths, ...): the detail is in the server log above
        job.error = _public_error(exc)
    job.finished_at = timezone.now()
    job.save()
    return job


def _public_error(exc):
    if isinstance(exc, PermissionError):
        return FORBIDDEN_ERROR
    if isinstance(exc, (listdef.DefinitionError, absence.ReportParamError)):
        return str(exc)[:500]   # our own validation messages, written for the user
    return GENERIC_ERROR


def submit(job):
    """Run a fresh/retried job inline when small, else leave it queued."""
    try:
        small = estimate_rows(job.organization, job.kind, job.params) <= INLINE_MAX_ROWS
    except Exception:  # noqa: BLE001 - let run_job record the real error
        small = True
    if small:
        return run_job(job)
    job.status = ReportJob.QUEUED
    job.save(update_fields=['status'])
    return job


def delete_file(job):
    if job.file:
        try:
            job.file.delete(save=False)
        except Exception:  # noqa: BLE001
            logger.warning('could not delete file of job %s', job.pk)
    job.file = None


def process_queue(limit=20, now=None):
    """Run queued jobs (oldest first). Returns number processed. Safe to run concurrently."""
    now = now or timezone.now()
    ReportJob.all_objects.filter(
        status=ReportJob.RUNNING, started_at__lt=now - timedelta(minutes=STALE_RUNNING_MINUTES),
    ).update(status=ReportJob.QUEUED)
    done = 0
    for _ in range(limit):
        with transaction.atomic():
            job = ReportJob.all_objects.select_for_update().filter(status=ReportJob.QUEUED).order_by(
                'created_at').first()
            if job is None:
                break
            if job.attempts >= MAX_ATTEMPTS:
                job.status = ReportJob.FAILED
                job.error = 'Gave up after repeated attempts'
                job.save(update_fields=['status', 'error'])
                continue
            job.status = ReportJob.RUNNING
            job.started_at = now
            job.save(update_fields=['status', 'started_at'])
        run_job(ReportJob.all_objects.select_related('organization', 'requested_by').get(pk=job.pk))
        done += 1
    return done


def purge_expired(now=None):
    now = now or timezone.now()
    n = 0
    for job in ReportJob.all_objects.filter(expires_at__lte=now).exclude(file=''):
        delete_file(job)
        job.save(update_fields=['file'])
        n += 1
    return n
