"""
Guardian-safety flags, pickup summary and student alerts.

URLs (all under /academics/students/<student_id>/):

    guardians/                              GET  list (staff+admin; ?include_ended=1)
    guardians/reorder/                      POST {guardian_ids: [...]}      (admin)
    guardians/<guardian_id>/                PATCH flags                      (admin)
    guardians/<guardian_id>/end/            POST  {end_date?}                (admin)
    guardians/<guardian_id>/restore/        POST  clears end_date            (admin)
    guardians/<guardian_id>/restriction/    PUT {note, expires_on?} / DELETE (admin)
    pickup-summary/                         GET   who may collect the child  (staff+admin)
    alerts/                                 GET   one combined list, role-filtered (staff+admin)
    custom-alerts/  , custom-alerts/<id>/   CRUD for custom alerts (admin write, staff read)

`guardian_id` is the Parent id. Parents and students always get 403. Every write is audit-logged.

Alert visibility (see build_alerts):
    custom, guardian restriction   school admin + school staff (gate/office need them)
    fee due                        school admin only (there is no accountant role)
    medical, behaviour             school admin + the student's class/subject teachers
"""
import logging

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import NotFound

from accounts.permissions import IsSchoolAdmin, IsStaffOrAdmin, get_role, is_school_admin
from tenants.mixins import require_organization, scope_by_organization
from tenants.permissions import IsSameTenant

from .models import ClassTeacher, Student, StudentParent, SubjectTeacher
from .models_safety import StudentAlert, relationship_active_q, restriction_is_active
from .serializers_guardians import (
    GuardianEndSerializer, GuardianFlagsSerializer, GuardianLinkSerializer,
    GuardianRestrictionSerializer, ReorderSerializer, StudentAlertSerializer,
)
from .soft_delete import record_audit

logger = logging.getLogger(__name__)

AUDITED_LINK_FIELDS = [
    'is_primary', 'can_pickup', 'is_emergency_contact', 'has_custody', 'lives_with', 'portal_access',
    'priority', 'end_date', 'restriction_note', 'restriction_expires_on',
]


def _snapshot(link):
    return {f: getattr(link, f) for f in AUDITED_LINK_FIELDS}


def _audit(request, student, link, action, before, extra):
    record_audit(request, student.organization, action, link, before=before, after=_snapshot(link),
                 extra={'student_id': str(student.pk), 'guardian_id': str(link.parent_id), **extra})


def get_student_or_404(request, student_id):
    organization = require_organization(request)
    student = (scope_by_organization(Student.objects.select_related('current_section', 'organization'), request)
               .filter(pk=student_id, organization=organization).first())
    if student is None:
        raise NotFound('Student not found.')
    return student


def _links(student):
    return (StudentParent.objects.filter(student=student, parent__deleted_at__isnull=True)
            .select_related('parent').order_by('priority', '-is_primary', 'parent__first_name', 'created_at'))


def _get_link(student, guardian_id):
    link = _links(student).filter(parent_id=guardian_id).first()
    if link is None:
        raise NotFound('This guardian is not linked to the student.')
    return link


class _ReadPermission:
    permission_classes = [IsAuthenticated, IsSameTenant, IsStaffOrAdmin]


class _WritePermission:
    permission_classes = [IsAuthenticated, IsSameTenant, IsSchoolAdmin]


class StudentGuardiansView(_ReadPermission, APIView):
    def get(self, request, student_id):
        student = get_student_or_404(request, student_id)
        links = _links(student)
        if request.query_params.get('include_ended') not in ('1', 'true', 'True'):
            links = links.filter(relationship_active_q())
        from accounts import field_policy
        data = [dict(row) for row in GuardianLinkSerializer(links, many=True).data]
        field_policy.apply(data, request.user, 'parent.contact')
        field_policy.apply(data, request.user, 'guardian.custody')
        return Response({'student': str(student.pk), 'count': len(data), 'results': data})


class GuardianDetailView(_WritePermission, APIView):
    def patch(self, request, student_id, guardian_id):
        student = get_student_or_404(request, student_id)
        link = _get_link(student, guardian_id)
        ser = GuardianFlagsSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        before = _snapshot(link)
        with transaction.atomic():
            for key, value in ser.validated_data.items():
                setattr(link, key, value)
            link.save()
            if ser.validated_data.get('is_primary') is True:
                # one primary per student
                StudentParent.objects.filter(student=student, is_primary=True).exclude(pk=link.pk).update(
                    is_primary=False)
        _audit(request, student, link, 'update', before, {'event': 'guardian_flags'})
        return Response(GuardianLinkSerializer(link).data)


class GuardianReorderView(_WritePermission, APIView):
    def post(self, request, student_id):
        student = get_student_or_404(request, student_id)
        ser = ReorderSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        ids = ser.validated_data['guardian_ids']
        if len(set(ids)) != len(ids):
            return Response({'guardian_ids': 'Each guardian may appear once.'}, status=status.HTTP_400_BAD_REQUEST)
        active = list(_links(student).filter(relationship_active_q()))
        by_guardian = {l.parent_id: l for l in active}
        unknown = [str(i) for i in ids if i not in by_guardian]
        if unknown:
            return Response({'guardian_ids': f'Not active guardians of this student: {", ".join(unknown)}'},
                            status=status.HTTP_400_BAD_REQUEST)
        # Listed guardians first, in order; any unlisted ones keep their relative order afterwards.
        ordered = [by_guardian[i] for i in ids] + [l for l in active if l.parent_id not in set(ids)]
        before = {str(l.parent_id): l.priority for l in active}
        with transaction.atomic():
            for position, link in enumerate(ordered, start=1):
                if link.priority != position:
                    link.priority = position
                    link.save(update_fields=['priority', 'updated_at'])
        record_audit(request, student.organization, 'update', student,
                     extra={'event': 'guardian_reorder', 'before': before,
                            'after': {str(l.parent_id): l.priority for l in ordered}})
        data = GuardianLinkSerializer(ordered, many=True).data
        return Response({'student': str(student.pk), 'count': len(data), 'results': data})


class GuardianEndView(_WritePermission, APIView):
    def post(self, request, student_id, guardian_id):
        student = get_student_or_404(request, student_id)
        link = _get_link(student, guardian_id)
        ser = GuardianEndSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        today = timezone.localdate()
        end_date = ser.validated_data.get('end_date') or today
        if link.end_date and link.end_date <= today:
            return Response({'detail': 'This relationship has already ended.'}, status=status.HTTP_400_BAD_REQUEST)
        before = _snapshot(link)
        link.end_date = end_date
        link.save(update_fields=['end_date', 'updated_at'])
        _audit(request, student, link, 'update', before, {'event': 'guardian_end'})
        return Response(GuardianLinkSerializer(link).data)


class GuardianRestoreView(_WritePermission, APIView):
    def post(self, request, student_id, guardian_id):
        student = get_student_or_404(request, student_id)
        link = _get_link(student, guardian_id)
        before = _snapshot(link)
        link.end_date = None
        link.save(update_fields=['end_date', 'updated_at'])
        _audit(request, student, link, 'restore', before, {'event': 'guardian_restore'})
        return Response(GuardianLinkSerializer(link).data)


class GuardianRestrictionView(_WritePermission, APIView):
    def put(self, request, student_id, guardian_id):
        student = get_student_or_404(request, student_id)
        link = _get_link(student, guardian_id)
        ser = GuardianRestrictionSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        before = _snapshot(link)
        link.restriction_note = ser.validated_data['note']
        link.restriction_expires_on = ser.validated_data.get('expires_on')
        link.save(update_fields=['restriction_note', 'restriction_expires_on', 'updated_at'])
        _audit(request, student, link, 'update', before, {'event': 'guardian_restriction_set'})
        return Response(GuardianLinkSerializer(link).data)

    post = put

    def delete(self, request, student_id, guardian_id):
        student = get_student_or_404(request, student_id)
        link = _get_link(student, guardian_id)
        before = _snapshot(link)
        link.restriction_note = ''
        link.restriction_expires_on = None
        link.save(update_fields=['restriction_note', 'restriction_expires_on', 'updated_at'])
        _audit(request, student, link, 'update', before, {'event': 'guardian_restriction_cleared'})
        return Response(GuardianLinkSerializer(link).data)


class PickupSummaryView(_ReadPermission, APIView):
    """Who may collect this child, for gate staff. Ended relationships are left out; an expired
    restriction no longer shows."""

    def get(self, request, student_id):
        student = get_student_or_404(request, student_id)
        today = timezone.localdate()
        links = _links(student).filter(relationship_active_q(), can_pickup=True, parent__is_active=True)
        people = [{
            'guardian_id': str(l.parent_id),
            'name': f'{l.parent.first_name} {l.parent.last_name}'.strip(),
            'relation': l.parent.relation,
            'phone': l.parent.phone,
            'alternate_phone': l.parent.alternate_phone,
            'priority': l.priority,
            'is_primary': l.is_primary,
            'restriction': l.restriction_note if restriction_is_active(l, today) else None,
            'restriction_expires_on': l.restriction_expires_on if restriction_is_active(l, today) else None,
        } for l in links]
        section = student.current_section
        return Response({
            'student': {
                'id': str(student.pk), 'name': student.full_name,
                'admission_number': student.admission_number,
                'section': section.full_name if section else None,
            },
            'count': len(people),
            'authorised': people,
        })


# ----------------------------------------------------------------------------------------
# Alerts
# ----------------------------------------------------------------------------------------

def teaches_student(user, student):
    """Class teacher (either model) or active subject teacher of the student's section."""
    profile = getattr(user, 'profile', None)
    section = student.current_section
    if profile is None or section is None:
        return False
    if section.class_teacher_id == profile.id:
        return True
    if ClassTeacher.objects.filter(section=section, teacher=profile).exists():
        return True
    return SubjectTeacher.objects.filter(section=section, teacher=profile, is_active=True).exists()


def _medical_summary(student):
    try:
        from health.services import medical_alert_summary
    except ImportError:
        return None
    try:
        return medical_alert_summary(student)
    except Exception:
        logger.exception('medical_alert_summary failed')
        return None


def _behaviour_summary(student):
    try:
        from conduct.services import behaviour_alert_summary
    except ImportError:
        return None
    try:
        return behaviour_alert_summary(student)
    except Exception:
        logger.exception('behaviour_alert_summary failed')
        return None


def _fee_overdue(student):
    from decimal import Decimal
    from fees.models import StudentFee
    today = timezone.localdate()
    fees = (StudentFee.objects.filter(student=student, due_date__lt=today)
            .exclude(status__in=['paid', 'waived', 'cancelled']).select_related('fee_structure'))
    return sum((f.amount_due for f in fees), Decimal('0.00'))


def _alert(type_, severity, title, summary, source, id_=None):
    return {'id': id_, 'type': type_, 'severity': severity, 'title': title, 'summary': summary,
            'source': source}


def build_alerts(user, student):
    """The single role-filtered alert list for one student."""
    role = get_role(user)
    admin = is_school_admin(user)
    today = timezone.localdate()
    alerts = []

    for a in StudentAlert.objects.filter(student=student, active=True):
        if a.is_current(today):
            alerts.append(_alert(a.type, a.severity, a.title, a.detail, 'custom', str(a.pk)))

    for l in _links(student).exclude(restriction_note=''):
        if restriction_is_active(l, today):
            name = f'{l.parent.first_name} {l.parent.last_name}'.strip()
            until = f' (until {l.restriction_expires_on:%d %b %Y})' if l.restriction_expires_on else ''
            alerts.append(_alert('guardian_restriction', 'critical', f'Pickup restriction: {name}',
                                 f'{l.restriction_note}{until}', 'guardian'))

    if admin:  # no accountant role exists: finance == school admin
        due = _fee_overdue(student)
        if due > 0:
            alerts.append(_alert('fee_due', 'warning', 'Fees overdue', f'Overdue amount: Rs. {due}', 'fees'))

    if admin or (role == 'school_staff' and teaches_student(user, student)):
        med = _medical_summary(student)
        if med:
            alerts.append(_alert('medical', 'critical', 'Medical alert', med['summary'], 'health'))
        beh = _behaviour_summary(student)
        if beh:
            alerts.append(_alert('behaviour', 'warning', 'Behaviour alert', beh['summary'], 'conduct'))
    return alerts


class StudentAlertsView(_ReadPermission, APIView):
    def get(self, request, student_id):
        student = get_student_or_404(request, student_id)
        alerts = build_alerts(request.user, student)
        return Response({'student': str(student.pk), 'count': len(alerts), 'results': alerts})


class CustomAlertListView(APIView):
    def get_permissions(self):
        cls = IsSchoolAdmin if self.request.method == 'POST' else IsStaffOrAdmin
        return [IsAuthenticated(), IsSameTenant(), cls()]

    def get(self, request, student_id):
        student = get_student_or_404(request, student_id)
        qs = StudentAlert.objects.filter(student=student)
        return Response(StudentAlertSerializer(qs, many=True).data)

    def post(self, request, student_id):
        student = get_student_or_404(request, student_id)
        ser = StudentAlertSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        alert = ser.save(student=student, organization=student.organization, created_by=request.user, type='custom')
        record_audit(request, student.organization, 'create', alert)
        return Response(StudentAlertSerializer(alert).data, status=status.HTTP_201_CREATED)


class CustomAlertDetailView(APIView):
    def get_permissions(self):
        cls = IsStaffOrAdmin if self.request.method == 'GET' else IsSchoolAdmin
        return [IsAuthenticated(), IsSameTenant(), cls()]

    def _get(self, request, student_id, alert_id):
        student = get_student_or_404(request, student_id)
        alert = StudentAlert.objects.filter(student=student, pk=alert_id).first()
        if alert is None:
            raise NotFound('Alert not found.')
        return student, alert

    def get(self, request, student_id, alert_id):
        _, alert = self._get(request, student_id, alert_id)
        return Response(StudentAlertSerializer(alert).data)

    def patch(self, request, student_id, alert_id):
        student, alert = self._get(request, student_id, alert_id)
        ser = StudentAlertSerializer(alert, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        before = StudentAlertSerializer(alert).data
        alert = ser.save()
        record_audit(request, student.organization, 'update', alert, before=dict(before),
                     after=dict(StudentAlertSerializer(alert).data))
        return Response(StudentAlertSerializer(alert).data)

    def delete(self, request, student_id, alert_id):
        student, alert = self._get(request, student_id, alert_id)
        record_audit(request, student.organization, 'delete', alert)
        alert.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
