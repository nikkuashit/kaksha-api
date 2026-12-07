"""
Bulk student + parent import endpoints (school admin only, tenant scoped).

    GET  academics/student-imports/                  audit list of import jobs
    GET  academics/student-imports/template/?format=xlsx|csv
    POST academics/student-imports/preview/          multipart `file` -> validation, no writes
    POST academics/student-imports/commit/           `token` (or `file`), `dry_run`, `update_existing`
"""
from django.core import signing
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

import hashlib
from datetime import timedelta

from accounts.permissions import IsSchoolAdmin
from tenants.mixins import require_organization
from tenants.permissions import IsSameTenant

from . import student_import as si
from .models_student_import import StudentImportJob

TOKEN_SALT = 'kaksha.student_import.v1'
TOKEN_MAX_AGE = 4 * 60 * 60  # seconds
CHUNK_DEFAULT = 50
CHUNK_MAX = 100
CHUNK_LOCK = timedelta(minutes=2)    # a running chunk blocks a parallel one for this long
STALE_AFTER = timedelta(minutes=15)  # an idle 'committing' job resumes from its saved offset


def _flag(value):
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _job_data(job):
    return {
        'id': str(job.id), 'filename': job.filename, 'file_type': job.file_type, 'status': job.status,
        'dry_run': job.dry_run, 'update_existing': job.update_existing,
        'created_by': job.created_by.get_username() if job.created_by_id else None,
        'total_rows': job.total_rows, 'valid_rows': job.valid_rows, 'error_rows': job.error_rows,
        'warning_rows': job.warning_rows, 'created_count': job.created_count, 'updated_count': job.updated_count,
        'skipped_count': job.skipped_count, 'failed_count': job.failed_count,
        'parents_created': job.parents_created, 'parents_linked': job.parents_linked,
        'error_message': job.error_message,
        'created_at': job.created_at, 'completed_at': job.completed_at,
    }


class StudentImportViewSet(viewsets.ViewSet):
    permission_classes = [IsSchoolAdmin, IsSameTenant]
    parser_classes = [MultiPartParser, FormParser]
    throttle_scope = None  # the commit action sets its own scope

    def perform_content_negotiation(self, request, force=False):
        # DRF treats ?format= as a renderer override (404 for "xlsx"); here it names the template type.
        renderer = self.get_renderers()[0]
        return renderer, renderer.media_type

    # ------------------------------------------------------------------ list
    def list(self, request):
        org = require_organization(request)
        qs = StudentImportJob.all_objects.filter(organization=org).defer('file_data').select_related('created_by')
        paginator = PageNumberPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([_job_data(j) for j in page])

    # ------------------------------------------------------------------ template
    @action(detail=False, methods=['get'], url_path='template')
    def template(self, request):
        kind = (request.query_params.get('format') or 'xlsx').lower()
        if kind not in ('xlsx', 'csv'):
            return Response({'error': 'format must be xlsx or csv', 'code': 'bad_format'}, status=400)
        content, content_type, filename = si.build_template(kind)
        response = HttpResponse(content, content_type=content_type)
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['Cache-Control'] = 'no-store'
        return response

    # ------------------------------------------------------------------ helpers
    def _read_upload(self, request):
        upload = request.FILES.get('file')
        if upload is None:
            raise si.ImportFileError('Attach the file in the "file" field.', code='no_file')
        if upload.size > si.MAX_FILE_BYTES:
            raise si.ImportFileError('File is larger than 5 MB.', status=413, code='file_too_large')
        return upload.name[:255], upload.read(si.MAX_FILE_BYTES + 1)

    @staticmethod
    def _error(exc):
        return Response({'error': exc.message, 'code': exc.code}, status=exc.status)

    @staticmethod
    def _store_counts(job, summary):
        job.total_rows = summary['total']
        job.valid_rows = summary['valid']
        job.error_rows = summary['errors']
        job.warning_rows = summary['warnings']

    # ------------------------------------------------------------------ preview
    @action(detail=False, methods=['post'], url_path='preview')
    def preview(self, request):
        org = require_organization(request)
        update_existing = _flag(request.data.get('update_existing', False))
        try:
            filename, data = self._read_upload(request)
            file_type, rows, ignored = si.parse_upload(filename, data)
        except si.ImportFileError as exc:
            return self._error(exc)

        results, summary = si.validate_rows(org, rows, update_existing)

        # Raw uploads are only kept between preview and commit; drop stale ones.
        StudentImportJob.all_objects.filter(
            organization=org, status='previewed', created_at__lt=timezone.now() - timedelta(days=1),
        ).exclude(file_data=None).update(file_data=None)

        job = StudentImportJob(
            organization=org, created_by=request.user, filename=filename, file_type=file_type,
            file_sha256=hashlib.sha256(data).hexdigest(), file_data=data, status='previewed',
            update_existing=update_existing,
        )
        self._store_counts(job, summary)
        job.save()
        token = signing.dumps({'j': str(job.id), 'o': str(org.id), 'u': request.user.id}, salt=TOKEN_SALT)
        return Response({
            'rows': [r.public() for r in results], 'summary': summary, 'token': token,
            'job_id': str(job.id), 'ignored_columns': ignored, 'update_existing': update_existing,
        })

    # ------------------------------------------------------------------ commit
    @staticmethod
    def _int_param(request, name, default, lo, hi):
        raw = request.data.get(name)
        if raw in (None, ''):
            return default
        try:
            return max(lo, min(hi, int(raw)))
        except (TypeError, ValueError):
            raise si.ImportFileError(f'{name} must be a whole number.', code='bad_param')

    @action(detail=False, methods=['post'], url_path='commit', throttle_scope='import_commit')
    def commit(self, request):
        """
        Chunked commit: each call writes rows [offset, offset+limit) (limit default 50, max 100).
        Call again with `next_offset` until `done`. `dry_run` validates the whole file in one call.
        """
        org = require_organization(request)
        dry_run = _flag(request.data.get('dry_run', False))
        token = request.data.get('token')
        try:
            offset = self._int_param(request, 'offset', 0, 0, si.MAX_ROWS)
            limit = self._int_param(request, 'limit', CHUNK_DEFAULT, 1, CHUNK_MAX)
        except si.ImportFileError as exc:
            return self._error(exc)

        now = timezone.now()
        if token:
            try:
                payload = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
            except signing.BadSignature:
                return Response({'error': 'This preview has expired. Upload the file again.', 'code': 'bad_token'}, status=400)
            if payload.get('o') != str(org.id) or payload.get('u') != request.user.id:
                return Response({'error': 'Invalid preview token.', 'code': 'bad_token'}, status=400)
            job_id = payload.get('j')
        else:
            try:
                filename, data = self._read_upload(request)
                file_type, _rows, _ = si.parse_upload(filename, data)
            except si.ImportFileError as exc:
                return self._error(exc)
            job = StudentImportJob(
                organization=org, created_by=request.user, filename=filename, file_type=file_type,
                file_sha256=hashlib.sha256(data).hexdigest(), file_data=data, status='previewed',
                update_existing=_flag(request.data.get('update_existing', False)),
            )
            job.save()
            job_id = job.id

        # ---- claim the chunk (lock the job row; refuse parallel / finished / foreign work)
        with transaction.atomic():
            job = StudentImportJob.all_objects.select_for_update().filter(pk=job_id, organization=org).first()
            if job is None:
                return Response({'error': 'Preview not found or expired. Upload the file again.', 'code': 'bad_token'}, status=400)
            if job.status in ('completed', 'failed') or (job.status == 'dry_run'):
                return Response({'error': 'This preview was already imported.', 'code': 'already_committed'}, status=409)
            if not job.file_data:
                return Response({'error': 'Preview not found or expired. Upload the file again.', 'code': 'bad_token'}, status=400)
            if not dry_run:
                if job.chunk_started_at and now - job.chunk_started_at < CHUNK_LOCK:
                    return Response({'error': 'Another chunk of this import is still running.', 'code': 'chunk_in_progress'}, status=409)
                stale = job.status == 'committing' and (job.last_chunk_at or job.created_at) < now - STALE_AFTER
                if stale:
                    offset = job.next_offset            # resume from the last saved position
                elif offset > job.next_offset:
                    return Response({'error': f'offset must be at most {job.next_offset}.', 'code': 'bad_offset',
                                     'next_offset': job.next_offset}, status=400)
                job.status = 'committing'
                job.chunk_started_at = now
                job.save(update_fields=['status', 'chunk_started_at'])
        update_existing = _flag(request.data['update_existing']) if 'update_existing' in request.data else job.update_existing
        replay = (not dry_run) and offset < job.next_offset  # slice already counted: idempotent re-run
        data, filename = bytes(job.file_data), job.filename

        try:
            _, rows, _ = si.parse_upload(filename, data)
            outcome = si.execute_import(
                org, request.user, rows, update_existing=update_existing, dry_run=dry_run,
                offset=0 if dry_run else offset, limit=None if dry_run else limit)
        except si.ImportFileError as exc:
            self._release(job)
            return self._error(exc)
        except Exception:
            self._release(job)
            raise

        chunk = outcome['summary']
        total = outcome['total']
        processed = len(outcome['rows'])
        next_offset = total if dry_run else offset + processed
        done = next_offset >= total

        if dry_run:
            summary_so_far = dict(chunk, processed=next_offset)
            status_text = 'dry_run'
            if not token:  # a throw-away job from a re-sent file: keep the audit row, drop the upload
                StudentImportJob.all_objects.filter(pk=job.pk).update(
                    status='dry_run', dry_run=True, file_data=None, completed_at=timezone.now(),
                    total_rows=chunk['total'], valid_rows=chunk['valid'], error_rows=chunk['errors'],
                    warning_rows=chunk['warnings'], chunk_started_at=None)
        else:
            with transaction.atomic():
                job = StudentImportJob.all_objects.select_for_update().get(pk=job.pk)
                if not replay:
                    job.created_count += chunk['created']
                    job.updated_count += chunk['updated']
                    job.skipped_count += chunk['skipped']
                    job.failed_count += chunk['failed']
                    job.parents_created += chunk['parents_created']
                    job.parents_linked += chunk['parents_linked']
                    job.next_offset = next_offset
                    if done:
                        job.status, job.completed_at = 'completed', timezone.now()
                        job.file_data = None  # never keep the upload after the last chunk
                job.update_existing, job.dry_run = update_existing, False
                job.last_chunk_at, job.chunk_started_at = timezone.now(), None
                job.save()
            summary_so_far = {
                'total': job.total_rows, 'valid': job.valid_rows, 'errors': job.error_rows, 'warnings': job.warning_rows,
                'created': job.created_count, 'updated': job.updated_count, 'skipped': job.skipped_count,
                'failed': job.failed_count, 'parents_created': job.parents_created, 'parents_linked': job.parents_linked,
                'processed': job.next_offset,
            }
            done = done if not replay else job.status == 'completed'
            status_text = job.status

        body = {
            'job_id': str(job.id), 'status': status_text, 'dry_run': dry_run, 'offset': offset,
            'next_offset': next_offset if not replay else job.next_offset, 'done': done, 'total': total,
            'summary_so_far': summary_so_far, 'summary': summary_so_far, 'rows': outcome['rows'],
            'credentials_filename': None, 'credentials_csv': None,
            'token': None if (done or dry_run) else signing.dumps(
                {'j': str(job.id), 'o': str(org.id), 'u': request.user.id}, salt=TOKEN_SALT),
        }
        if not dry_run:
            if offset == 0 or outcome['credentials']:
                # Only the first chunk carries the header, so the client can simply concatenate chunks.
                body['credentials_csv'] = si.credentials_csv(outcome['credentials'], header=(offset == 0))
            if offset == 0:
                stamp = timezone.now().strftime('%Y%m%d-%H%M')
                body['credentials_filename'] = f'parent-logins-{stamp}.csv'
        response = Response(body, status=status.HTTP_200_OK)
        response['Cache-Control'] = 'no-store'
        return response

    @staticmethod
    def _release(job):
        StudentImportJob.all_objects.filter(pk=job.pk).update(chunk_started_at=None)
