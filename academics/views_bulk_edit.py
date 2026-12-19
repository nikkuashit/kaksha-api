"""
Mass edit endpoints (school admin only, tenant scoped).

    GET  academics/bulk-edit/                 the school's last 10 mass edits (to undo one)
    POST academics/bulk-edit/preview/         {student_ids[<=500], change: {kind, ...}} -> rows, writes nothing
    POST academics/bulk-edit/<id>/apply/      applies the rows that have no problem
    POST academics/bulk-edit/<id>/undo/       within 24 hours, once; rows changed since are left alone and reported
"""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from accounts.permissions import IsSchoolAdmin
from tenants.audit import audit_batch, record_audit
from tenants.mixins import require_organization, scope_by_organization
from tenants.permissions import IsSameTenant

from . import bulk_edit
from .models_bulk_edit import BulkEditJob

PREVIEW_VALID = timedelta(hours=1)
UNDO_WINDOW = timedelta(hours=24)
LIST_SIZE = 10


def _summary(rows):
    return {'total': len(rows),
            'will_change': sum(1 for r in rows if not r['problem'] and not r['skip']),
            'unchanged': sum(1 for r in rows if r['skip'] and not r['problem']),
            'problems': sum(1 for r in rows if r['problem']),
            'warnings': sum(1 for r in rows if r['warning'])}


def _payload(job, with_rows=True):
    now = timezone.now()
    out = {'id': str(job.pk), 'kind': job.kind, 'status': job.status, 'created_at': job.created_at,
           'applied_at': job.applied_at, 'undone_at': job.undone_at, 'expires_at': job.expires_at,
           'applied_count': job.applied_count, 'skipped_count': job.skipped_count,
           'restored_count': job.restored_count, 'conflict_count': job.conflict_count,
           'total': len(job.student_ids), 'summary': _summary(job.rows),
           'can_undo': job.status == 'applied' and job.expires_at > now,
           'can_apply': job.status == 'previewed' and job.expires_at > now,
           'created_by': job.created_by.get_username() if job.created_by_id else ''}
    if with_rows:
        out['rows'] = job.rows
    return out


def _evaluate_all(request, kind, change, ids):
    """(handler, target, rows) with one row per requested student, in the order requested."""
    handler = bulk_edit.handler_for(kind)
    target = handler.resolve(request, change)
    students = bulk_edit.students_for(request, ids)
    rows = []
    for sid in ids:
        student = students.get(sid)
        if student is None:                       # not in this school (or deleted): say nothing more than that
            rows.append({'student_id': sid, 'name': '', 'admission_number': '', 'from': '', 'to': '',
                         'problem': 'Student not found in this school', 'skip': False, 'warning': None})
        else:
            rows.append(handler.evaluate(student, target))
    return handler, target, rows, students


class BulkEditViewSet(viewsets.ViewSet):
    permission_classes = [IsSchoolAdmin, IsSameTenant]
    throttle_scope = 'bulk_edit'

    def list(self, request):
        org = require_organization(request)
        jobs = BulkEditJob.all_objects.filter(organization=org).exclude(status='previewed').select_related('created_by')
        return Response({'results': [_payload(j, with_rows=False) for j in jobs[:LIST_SIZE]]})

    @action(detail=False, methods=['post'])
    def preview(self, request):
        org = require_organization(request)
        body = request.data if hasattr(request.data, 'get') else {}
        ids = bulk_edit.clean_ids(body.get('student_ids'))
        change = body.get('change')
        if not isinstance(change, dict):
            raise ValidationError({'change': 'Say what to change.'})
        kind = change.get('kind')
        _, _, rows, _ = _evaluate_all(request, kind, change, ids)
        job = BulkEditJob.all_objects.create(
            organization=org, created_by=request.user, kind=kind, params=_jsonable(change), student_ids=ids,
            rows=rows, expires_at=timezone.now() + PREVIEW_VALID)
        return Response(_payload(job), status=status.HTTP_201_CREATED)

    def _job(self, request, pk, for_update=True):
        org = require_organization(request)
        qs = scope_by_organization(BulkEditJob.all_objects.all(), request)
        if for_update:
            qs = qs.select_for_update()
        try:
            return qs.filter(pk=pk, organization=org).first()
        except Exception:
            return None

    @action(detail=True, methods=['post'])
    def apply(self, request, pk=None):
        org = require_organization(request)
        with transaction.atomic():
            job = self._job(request, pk)
            if job is None:
                return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
            if job.status != 'previewed':
                return Response({'detail': 'This change was already applied.', 'code': 'already_applied'},
                                status=status.HTTP_409_CONFLICT)
            if job.expires_at <= timezone.now():
                return Response({'detail': 'This preview has expired. Preview the change again.', 'code': 'expired'},
                                status=status.HTTP_400_BAD_REQUEST)
            handler, target, rows, students = _evaluate_all(request, job.kind, job.params, job.student_ids)
            snapshot, applied, skipped = [], 0, 0
            with audit_batch(request, f'bulk edit: {job.kind}', org, {'job': str(job.pk)}):
                for row in rows:
                    if row['problem'] or row['skip']:
                        skipped += 1
                        continue
                    student = students[row['student_id']]
                    before, after = handler.apply(student, target)
                    snapshot.append({'student_id': row['student_id'], 'before': before, 'after': after})
                    applied += 1
            now = timezone.now()
            job.status, job.rows, job.snapshot = 'applied', rows, snapshot
            job.applied_count, job.skipped_count = applied, skipped
            job.applied_at, job.expires_at = now, now + UNDO_WINDOW
            job.save()
            record_audit(request, org, 'bulk_edit_apply', job, extra={'kind': job.kind, 'applied': applied, 'skipped': skipped})
        return Response(_payload(job))

    @action(detail=True, methods=['post'])
    def undo(self, request, pk=None):
        org = require_organization(request)
        with transaction.atomic():
            job = self._job(request, pk)
            if job is None:
                return Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
            if job.status != 'applied':
                return Response({'detail': 'Only an applied change can be undone, and only once.', 'code': 'not_undoable'},
                                status=status.HTTP_409_CONFLICT)
            if job.expires_at <= timezone.now():
                return Response({'detail': 'The 24 hours to undo this change have passed.', 'code': 'expired'},
                                status=status.HTTP_400_BAD_REQUEST)
            handler = bulk_edit.handler_for(job.kind)
            students = bulk_edit.students_for(request, [e['student_id'] for e in job.snapshot])
            restored, conflicts = 0, []
            with audit_batch(request, f'undo bulk edit: {job.kind}', org, {'job': str(job.pk)}):
                for entry in job.snapshot:
                    student = students.get(entry['student_id'])
                    if student is not None and handler.undo(student, entry['before'], entry['after']):
                        restored += 1
                    else:
                        conflicts.append({'student_id': entry['student_id'],
                                          'name': student.full_name if student else ''})
            job.status, job.restored_count, job.conflict_count, job.undone_at = 'undone', restored, len(conflicts), timezone.now()
            job.save()
            record_audit(request, org, 'bulk_edit_undo', job, extra={'kind': job.kind, 'restored': restored, 'conflicts': len(conflicts)})
        return Response({**_payload(job, with_rows=False), 'conflicts': conflicts})

    def retrieve(self, request, pk=None):
        job = self._job(request, pk, for_update=False)
        return Response(_payload(job)) if job else Response({'detail': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)


def _jsonable(change):
    """The change as stored: only the keys a handler reads, ids as text."""
    keys = ('kind', 'section_id', 'house_id', 'pickup_route', 'pickup_stop', 'drop_route', 'drop_stop')
    return {k: (str(v) if v not in (None, '') else None) for k, v in change.items() if k in keys}
