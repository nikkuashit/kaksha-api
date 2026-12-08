"""
Report queue: create, run and expire ReportJobs.

Small jobs (<= INLINE_MAX_ROWS estimated rows) run inline in the request. Bigger ones stay
`queued` until `python manage.py process_report_jobs` picks them up (cron it; shared hosting has
no Celery/Redis). A job re-checks the requester's role when it runs.
"""
import logging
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
        job.error = (str(exc) or exc.__class__.__name__)[:500]
    job.finished_at = timezone.now()
    job.save()
    return job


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
