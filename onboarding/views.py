"""
Onboarding import endpoints (school admin only, strictly tenant scoped). Mounted at /onboarding/.

    GET    datasets/                          registry + per-dataset status
    GET    datasets/<key>/template/?file_format=xlsx|csv
    GET    template/?datasets=a,b             full workbook (default: every dataset)
    GET    runs/                              audit list
    POST   runs/                              multipart `file` (+ `dataset` for a CSV): parse + validate, NO writes
    GET    runs/<id>/?dataset=&status=&page=&page_size=
    POST   runs/<id>/commit/                  `limit`, `valid_only`  (call again until `done`)
    GET    runs/<id>/errors/                  xlsx with only the failed rows
    DELETE runs/<id>/                         cancel
"""
import csv
import hashlib
import io
from datetime import timedelta

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from accounts.permissions import IsSchoolAdmin
from academics.student_import import ImportFileError
from tenants.audit import record_audit
from tenants.mixins import require_organization
from tenants.permissions import IsSameTenant

from . import engine, parsing, registry, templates
from .models import OnboardingRun

CHUNK_DEFAULT = 50
CHUNK_MAX = 100
CHUNK_LOCK = timedelta(minutes=2)
ISSUE_CAP = 500
PAGE_DEFAULT, PAGE_MAX = 50, 200
ACTIVE = ('validated', 'committing')


def _extras_payload(ctx, offset):
    """Downloadable artefacts a dataset produced in this chunk (e.g. generated logins), as CSV text. Only the
    first chunk (offset 0) carries the header row, so the client simply concatenates the chunks."""
    out = {}
    for name, extra in ctx.extras.items():
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator='\r\n')
        if offset == 0:
            writer.writerow(extra['columns'])
        for row in extra['rows']:
            writer.writerow([parsing.export_cell(row.get(c, '')) for c in extra['columns']])
        out[name] = {'filename': extra['filename'], 'columns': extra['columns'], 'csv': buf.getvalue(),
                     'count': len(extra['rows'])}
    return out


def _flag(value):
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _file_error(exc):
    return Response({'error': exc.message, 'code': exc.code}, status=exc.status)


# ---------------------------------------------------------------------------- datasets & templates
def _dataset_info(ds, org, last_imports):
    unmet = [d for d in ds.depends_on if registry.get(d) and registry.get(d).existing_count(org) == 0]
    return {
        'key': ds.key, 'label': ds.label, 'description': ds.description, 'feeds': ds.feeds,
        'sheet_name': ds.sheet_name, 'order': ds.order, 'depends_on': list(ds.depends_on),
        'soft_depends_on': list(ds.soft_depends_on), 'natural_key': list(ds.natural_key),
        'module_link': ds.module_link,
        'columns': [{'name': c.name, 'label': c.label, 'required': c.required, 'type': c.type,
                     'choices': list(c.choices), 'help': c.help, 'example': c.example,
                     'max_length': c.max_length} for c in ds.columns],
        'existing_count': ds.existing_count(org),
        'last_import': last_imports.get(ds.key),
        'dependencies_met': not unmet, 'missing_dependencies': unmet,
    }


def _last_imports(org):
    last = {}
    runs = OnboardingRun.all_objects.filter(organization=org, status='done').order_by('-completed_at')[:20]
    for run in runs:
        for key, counts in (run.commit_summary or {}).items():
            last.setdefault(key, {'run_id': str(run.id), 'at': run.completed_at,
                                  'created': counts.get('created', 0), 'updated': counts.get('updated', 0)})
    return last


@api_view(['GET'])
@permission_classes([IsSchoolAdmin, IsSameTenant])
def dataset_list(request):
    org = require_organization(request)
    last = _last_imports(org)
    return Response({'datasets': [_dataset_info(ds, org, last) for ds in registry.all_datasets()]})


def _file_response(content, content_type, filename):
    response = HttpResponse(content, content_type=content_type)
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response['Cache-Control'] = 'no-store'
    return response


@api_view(['GET'])
@permission_classes([IsSchoolAdmin, IsSameTenant])
def workbook_template(request):
    org = require_organization(request)
    raw = request.query_params.get('datasets', '')
    keys = [k.strip() for k in raw.split(',') if k.strip()]
    unknown = [k for k in keys if registry.get(k) is None]
    if unknown:
        return Response({'error': 'Unknown dataset: ' + ', '.join(unknown), 'code': 'unknown_dataset'}, status=400)
    datasets = registry.ordered(set(keys) if keys else None)
    return _file_response(*templates.build_workbook(datasets, org))


@api_view(['GET'])
@permission_classes([IsSchoolAdmin, IsSameTenant])
def dataset_template(request, key):
    org = require_organization(request)
    ds = registry.get(key)
    if ds is None:
        return Response({'error': 'Unknown dataset.', 'code': 'unknown_dataset'}, status=404)
    kind = (request.query_params.get('file_format') or 'xlsx').lower()
    if kind == 'csv':
        return _file_response(*templates.csv_template(ds))
    if kind != 'xlsx':
        return Response({'error': 'file_format must be xlsx or csv', 'code': 'bad_format'}, status=400)
    return _file_response(*templates.build_workbook([ds], org))


# ---------------------------------------------------------------------------- runs
def _row_dict(row, action_override=None):
    return {'row': row.number, 'action': 'error' if row.errors else (row.action or ''),
            'errors': row.errors, 'warnings': row.warnings, 'data': row.raw}


def _summary_from(parsed, report):
    return {
        'order': report.order(),
        'datasets': {k: d.counts() for k, d in report.datasets.items()},
        'totals': report.totals(),
        'sheet_errors': {k: d.sheet_error for k, d in report.datasets.items() if d.sheet_error},
        'ignored_columns': {k: d.ignored_columns for k, d in report.datasets.items() if d.ignored_columns},
        'warnings': list(parsed.warnings),
    }


def run_data(run):
    summary = run.summary or {}
    labels = {k: (registry.get(k).label if registry.get(k) else k) for k in summary.get('order', [])}
    return {
        'id': str(run.id), 'filename': run.filename, 'file_type': run.file_type, 'status': run.status,
        'valid_only': run.valid_only,
        'created_by': run.created_by.get_username() if run.created_by_id else None,
        'created_at': run.created_at, 'completed_at': run.completed_at,
        'order': summary.get('order', []), 'labels': labels, 'datasets': summary.get('datasets', {}),
        'totals': summary.get('totals', {}), 'sheet_errors': summary.get('sheet_errors', {}),
        'ignored_columns': summary.get('ignored_columns', {}), 'warnings': summary.get('warnings', []),
        'commit': {'next_offset': run.next_offset, 'total': run.total_rows,
                   'done': run.status == 'done', 'summary': run.commit_summary or {}},
        'error_message': run.error_message,
    }


def _issues(run, cap=ISSUE_CAP):
    out, truncated = [], False
    for key in (run.summary or {}).get('order', []):
        for r in (run.row_results or {}).get(key, []):
            if r['errors'] or r['warnings'] or r.get('commit') == 'failed':
                if len(out) >= cap:
                    truncated = True
                    continue
                out.append({'sheet': key, **r})
    return out, truncated


class OnboardingRunViewSet(viewsets.ViewSet):
    permission_classes = [IsSchoolAdmin, IsSameTenant]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    throttle_scope = None

    def initial(self, request, *args, **kwargs):
        self.throttle_scope = {'create': 'onboarding_upload', 'commit': 'import_commit'}.get(self.action)
        super().initial(request, *args, **kwargs)

    def _run(self, request, pk, lock=False):
        org = require_organization(request)
        qs = OnboardingRun.all_objects.filter(organization=org)
        if lock:
            qs = qs.select_for_update()
        try:
            return qs.filter(pk=pk).first()
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _missing():
        return Response({'error': 'Import not found.', 'code': 'not_found'}, status=404)

    # ------------------------------------------------------------------ list / create
    def list(self, request):
        from rest_framework.pagination import PageNumberPagination
        org = require_organization(request)
        qs = OnboardingRun.all_objects.filter(organization=org).defer('file_data', 'row_results').select_related('created_by')
        paginator = PageNumberPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([run_data(r) for r in page])

    def create(self, request):
        org = require_organization(request)
        upload = request.FILES.get('file')
        if upload is None:
            return _file_error(ImportFileError('Attach the file in the "file" field.', code='no_file'))
        if upload.size > parsing.MAX_FILE_BYTES:
            return _file_error(ImportFileError('File is larger than 5 MB.', status=413, code='file_too_large'))
        filename, data = upload.name[:255], upload.read(parsing.MAX_FILE_BYTES + 1)
        try:
            dataset_key = str(request.data.get('dataset') or '').strip()[:60]
            parsed = parsing.parse_upload(filename, data, dataset_key or None)
        except ImportFileError as exc:
            return _file_error(exc)

        report = engine.validate(org, request.user, parsed, request)
        run = OnboardingRun(
            organization=org, created_by=request.user, filename=filename, dataset=dataset_key, file_type=parsed.file_type,
            file_sha256=hashlib.sha256(data).hexdigest(), file_data=data, status='validated',
            summary=_summary_from(parsed, report),
            row_results={k: [_row_dict(r) for r in d.rows] for k, d in report.datasets.items()},
            total_rows=len(engine.plan_list(report)),
        )
        # Raw uploads are only needed between validate and commit: drop stale ones.
        OnboardingRun.all_objects.filter(
            organization=org, status__in=ACTIVE, created_at__lt=timezone.now() - timedelta(days=1),
        ).exclude(file_data=None).update(file_data=None, status='cancelled')
        run.save()
        body = run_data(run)
        body['issues'], body['issues_truncated'] = _issues(run)
        return Response(body, status=201)

    # ------------------------------------------------------------------ detail
    def retrieve(self, request, pk=None):
        run = self._run(request, pk)
        if run is None:
            return self._missing()
        dataset = request.query_params.get('dataset')
        status = (request.query_params.get('status') or 'all').lower()
        try:
            page = max(1, int(request.query_params.get('page', 1)))
            size = max(1, min(PAGE_MAX, int(request.query_params.get('page_size', PAGE_DEFAULT))))
        except ValueError:
            return Response({'error': 'page and page_size must be numbers.', 'code': 'bad_param'}, status=400)
        rows = []
        for key in run.summary.get('order', []):
            if dataset and key != dataset:
                continue
            for r in run.row_results.get(key, []):
                failed = bool(r['errors']) or r.get('commit') == 'failed'
                if status == 'error' and not failed:
                    continue
                if status == 'warning' and not (r['warnings'] and not failed):
                    continue
                if status == 'ok' and (failed or r['warnings']):
                    continue
                rows.append({'sheet': key, **r})
        start = (page - 1) * size
        body = run_data(run)
        body['rows'] = {'count': len(rows), 'page': page, 'page_size': size, 'results': rows[start:start + size]}
        return Response(body)

    # ------------------------------------------------------------------ cancel
    def destroy(self, request, pk=None):
        with transaction.atomic():
            run = self._run(request, pk, lock=True)
            if run is None:
                return self._missing()
            if run.status == 'done':
                return Response({'error': 'This import is already finished and cannot be cancelled.', 'code': 'already_done'}, status=409)
            had_progress = run.next_offset > 0 and run.status != 'cancelled'
            run.status, run.file_data, run.chunk_started_at = 'cancelled', None, None
            run.completed_at = timezone.now()
            run.save()
        if had_progress:
            self._audit(request, run, 'cancelled')
        return Response(status=204)

    # ------------------------------------------------------------------ commit
    def commit(self, request, pk=None):
        org = require_organization(request)
        try:
            limit = max(1, min(CHUNK_MAX, int(request.data.get('limit') or CHUNK_DEFAULT)))
            offset_arg = request.data.get('offset')
            offset_arg = None if offset_arg in (None, '') else int(offset_arg)
        except (TypeError, ValueError):
            return Response({'error': 'limit and offset must be whole numbers.', 'code': 'bad_param'}, status=400)
        now = timezone.now()
        with transaction.atomic():
            run = self._run(request, pk, lock=True)
            if run is None:
                return self._missing()
            if run.status == 'done':
                body = run_data(run)
                body.update(done=True, next_offset=run.next_offset, total=run.total_rows, rows=[])
                return Response(body)
            if run.status not in ACTIVE or not run.file_data:
                return Response({'error': 'This import was cancelled or expired. Upload the file again.', 'code': 'not_active'}, status=409)
            if offset_arg is not None and offset_arg > run.next_offset:
                return Response({'error': f'offset must be at most {run.next_offset}.', 'code': 'bad_offset',
                                 'next_offset': run.next_offset}, status=400)
            if offset_arg is not None and offset_arg < run.next_offset:
                body = run_data(run)       # replay of a finished chunk: report state, write nothing
                body.update(done=False, next_offset=run.next_offset, total=run.total_rows, rows=[])
                return Response(body)
            if run.chunk_started_at and now - run.chunk_started_at < CHUNK_LOCK:
                return Response({'error': 'Another part of this import is still running.', 'code': 'chunk_in_progress'}, status=409)
            if run.next_offset == 0:
                run.valid_only = _flag(request.data.get('valid_only', False))
                if (run.summary.get('totals', {}).get('errors') or run.summary.get('sheet_errors')) and not run.valid_only:
                    return Response({'error': 'Some rows have mistakes. Fix them, or choose to import only the valid rows.',
                                     'code': 'has_errors'}, status=409)
            run.status, run.chunk_started_at = 'committing', now
            run.save(update_fields=['status', 'chunk_started_at', 'valid_only'])
            offset, data, filename = run.next_offset, bytes(run.file_data), run.filename
            dataset_key = run.dataset or None

        try:
            parsed = parsing.parse_upload(filename, data, dataset_key)
            report = engine.validate(org, request.user, parsed, request, mode='commit')
            entries, total = engine.commit_chunk(report, offset, limit, run.valid_only)
        except Exception as exc:  # noqa: BLE001
            OnboardingRun.all_objects.filter(pk=run.pk).update(chunk_started_at=None)
            if isinstance(exc, ImportFileError):
                return _file_error(exc)
            raise

        with transaction.atomic():
            run = OnboardingRun.all_objects.select_for_update().get(pk=run.pk)
            index = {(k, r['row']): r for k, rows in run.row_results.items() for r in rows}
            summary = run.commit_summary or {}
            for e in entries:
                counts = summary.setdefault(e['sheet'], dict(created=0, updated=0, unchanged=0, failed=0, skipped=0))
                counts[e['status']] += 1
                stored = index.get((e['sheet'], e['row']))
                if stored is not None:
                    stored['commit'], stored['message'] = e['status'], e['message']
            run.commit_summary = summary
            run.row_results = run.row_results
            run.next_offset = offset + len(entries)
            run.total_rows = total
            done = run.next_offset >= total
            if done:
                run.status, run.completed_at, run.file_data = 'done', timezone.now(), None
            run.last_chunk_at, run.chunk_started_at = timezone.now(), None
            run.save()
        if done:
            self._audit(request, run, 'completed')
        body = run_data(run)
        body.update(done=done, next_offset=run.next_offset, total=total, rows=entries)
        body['extras'] = _extras_payload(report.ctx, offset)
        response = Response(body)
        response['Cache-Control'] = 'no-store'
        return response

    @staticmethod
    def _audit(request, run, outcome):
        totals = {'created': 0, 'updated': 0, 'unchanged': 0, 'failed': 0, 'skipped': 0}
        for counts in (run.commit_summary or {}).values():
            for k in totals:
                totals[k] += counts.get(k, 0)
        record_audit(request, run.organization, 'import', run, extra={
            'feature': 'onboarding', 'outcome': outcome, 'file_type': run.file_type, 'valid_only': run.valid_only,
            'totals': totals, 'datasets': {k: dict(v) for k, v in (run.commit_summary or {}).items()},
        })

    # ------------------------------------------------------------------ error report
    def errors(self, request, pk=None):
        run = self._run(request, pk)
        if run is None:
            return self._missing()
        blocks = []
        for key in run.summary.get('order', []):
            ds = registry.get(key)
            if ds is None:
                continue
            rows = []
            for r in run.row_results.get(key, []):
                messages = [e['message'] for e in r['errors']]
                if r.get('commit') == 'failed' and r.get('message') and not messages:
                    messages = [r['message']]
                if messages:
                    rows.append({'row': r['row'], 'data': r['data'], 'messages': messages})
            blocks.append((ds, rows))
        content = templates.build_error_report(blocks)
        if content is None:
            return Response({'error': 'There are no failed rows in this import.', 'code': 'no_errors'}, status=404)
        return _file_response(content, templates.XLSX_TYPE, 'kaksha_import_errors.xlsx')
