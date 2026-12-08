"""Health endpoints. Every view authorises through health.access (never the
queryset alone) and never reveals whether a student exists in another school."""
import datetime

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from academics.models import Section, Student
from accounts.permissions import DRIVER, IsSchoolAdminOrNurse as IsSchoolAdmin, get_role, is_school_admin
from tenants.mixins import require_organization
from tenants.permissions import IsSameTenant

from . import serializers as ser
from .access import access_level, can_manage_health, is_class_teacher_of, teaches_section
from .audit import audit
from .exports import build_csv, build_pdf
from .models import SickBayVisit, StudentHealthRecord, VaccinationRecord
from .services import emergency_card, parent_contacts


class AnyFormatNegotiation(DefaultContentNegotiation):
    """`?format=csv|pdf` is ours, not DRF's renderer override (which would 404)."""

    def filter_renderers(self, renderers, format):
        return renderers


def _get_student(request, student_id):
    org = require_organization(request)
    student = (Student.all_objects.select_related('current_section__grade')
               .filter(organization=org, id=student_id).first())
    if student is None or getattr(student, 'deleted_at', None) is not None:
        raise NotFound('Student not found.')
    return student


def _authorised_student(request, student_id, allowed):
    """Student the caller may touch at one of the `allowed` levels, else 404 for
    parents (never confirm another family's child) or 403 for staff."""
    student = _get_student(request, student_id)
    level = access_level(request, student)
    if level not in allowed:
        if level is None and get_role(request.user) == 'parent':
            raise NotFound('Student not found.')
        raise PermissionDenied('You do not have access to this health information.')
    return student, level


class HealthBaseView(APIView):
    permission_classes = [IsAuthenticated, IsSameTenant]


class HealthRecordView(HealthBaseView):
    """GET/PUT/PATCH /health/students/<id>/record/ and
    /health/my-children/<id>/record/ (parent_only). PUT behaves like PATCH:
    only the keys sent are changed."""
    parent_only = False

    def _load(self, request, student_id, allowed):
        student, level = _authorised_student(request, student_id, allowed)
        if self.parent_only and level != 'parent':
            raise NotFound('Student not found.')
        return student, level

    def get(self, request, student_id):
        student, level = self._load(request, student_id, ('full', 'summary', 'parent'))
        record = StudentHealthRecord.all_objects.select_related('verified_by').filter(student=student).first()
        org = request.organization
        if level == 'parent':
            return Response(ser.parent_shape(student, record))
        audit(request, org, 'view_health', student, extra={'level': level})
        if level == 'summary':
            return Response(ser.summary_shape(student, record, parent_contacts(student)))
        return Response(ser.full_shape(student, record))

    def put(self, request, student_id):
        return self.patch(request, student_id)

    @transaction.atomic
    def patch(self, request, student_id):
        student, level = self._load(request, student_id, ('full', 'parent'))
        org = request.organization
        serializer_cls = (ser.AdminHealthRecordWriteSerializer if level == 'full'
                          else ser.HealthRecordWriteSerializer)
        record = StudentHealthRecord.all_objects.filter(student=student).first()
        s = serializer_cls(instance=record, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        data = s.validated_data
        if record is None:
            record = StudentHealthRecord(student=student, organization=org)
        for key, value in data.items():
            setattr(record, key, value)
        if 'parent_consent_to_treat' in data and 'consent_recorded_on' not in data:
            record.consent_recorded_on = timezone.localdate() if data['parent_consent_to_treat'] else None
        record.updated_by = request.user
        now = timezone.now()
        if level == 'parent':
            record.submitted_by_parent = True
            record.last_parent_update_at = now
            record.verified_by = None
            record.verified_at = None
        record.save()
        audit(request, org, 'update', record,
              extra={'fields': sorted(data.keys()), 'by': level, 'student_id': str(student.id)})
        return Response(ser.full_shape(student, record) if level == 'full'
                        else ser.parent_shape(student, record))


class VerifyView(HealthBaseView):
    permission_classes = [IsAuthenticated, IsSameTenant, IsSchoolAdmin]

    def post(self, request, student_id):
        student, _ = _authorised_student(request, student_id, ('full',))
        record = StudentHealthRecord.all_objects.filter(student=student).first()
        if record is None:
            raise NotFound('No health record to verify.')
        record.verified_by = request.user
        record.verified_at = timezone.now()
        record.save(update_fields=['verified_by', 'verified_at', 'updated_at'])
        audit(request, request.organization, 'update', record,
              extra={'fields': ['verified_at'], 'by': 'full', 'student_id': str(student.id)})
        return Response(ser.full_shape(student, record))


class VaccinationView(HealthBaseView):
    """GET (admin, parent of the child), POST/DELETE (admin)."""

    def get(self, request, student_id):
        student, level = _authorised_student(request, student_id, ('full', 'parent'))
        rows = VaccinationRecord.all_objects.filter(student=student, organization=request.organization)
        if level == 'full':
            audit(request, request.organization, 'view_health', student, extra={'part': 'vaccinations'})
        return Response(ser.VaccinationSerializer(rows, many=True).data)

    def post(self, request, student_id):
        student, _ = _authorised_student(request, student_id, ('full',))
        s = ser.VaccinationSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        row = s.save(student=student, organization=request.organization, recorded_by=request.user)
        audit(request, request.organization, 'update', row,
              extra={'kind': 'vaccination_create', 'student_id': str(student.id)})
        return Response(ser.VaccinationSerializer(row).data, status=status.HTTP_201_CREATED)

    def delete(self, request, student_id):
        """DELETE /health/students/<id>/vaccinations/?id=<vaccination id>"""
        student, _ = _authorised_student(request, student_id, ('full',))
        vid = request.query_params.get('id')
        row = (VaccinationRecord.all_objects.filter(
            student=student, organization=request.organization, id=vid).first()
            if _is_uuid(vid) else None)
        if row is None:
            raise NotFound('Vaccination not found.')
        audit(request, request.organization, 'update', row,
              extra={'kind': 'vaccination_delete', 'student_id': str(student.id)})
        row.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def _is_uuid(value):
    import uuid
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, TypeError):
        return False


class SickBayView(HealthBaseView):
    """GET (admin, parent of the child). POST: admin, or a teacher who teaches
    the child (a teacher cannot read the log back: the free text is sensitive)."""

    def get(self, request, student_id):
        student, level = _authorised_student(request, student_id, ('full', 'parent'))
        rows = SickBayVisit.all_objects.filter(student=student, organization=request.organization)
        if level == 'full':
            audit(request, request.organization, 'view_health', student, extra={'part': 'sickbay'})
        return Response(ser.SickBayVisitSerializer(rows, many=True).data)

    def post(self, request, student_id):
        student, _ = _authorised_student(request, student_id, ('full', 'summary'))
        s = ser.SickBayVisitSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        extra = {} if 'visited_at' in s.validated_data else {'visited_at': timezone.now()}
        row = s.save(student=student, organization=request.organization,
                     recorded_by=request.user, **extra)
        audit(request, request.organization, 'update', row,
              extra={'kind': 'sickbay_create', 'student_id': str(student.id)})
        return Response(ser.SickBayVisitSerializer(row).data, status=status.HTTP_201_CREATED)


class EmergencyListView(HealthBaseView):
    """GET /health/classes/<section_id>/emergency-list/?format=json|csv|pdf
    for admins and that section's class teacher."""
    content_negotiation_class = AnyFormatNegotiation

    def get(self, request, section_id):
        org = require_organization(request)
        section = (Section.objects.select_related('grade', 'academic_year')
                   .filter(id=section_id, academic_year__organization=org).first())
        if section is None:
            raise NotFound('Class not found.')
        if not (can_manage_health(request.user) or is_class_teacher_of(request.user, section)):
            raise PermissionDenied('Only administrators and the class teacher can export this.')
        students = (Student.all_objects.select_related('current_section__grade')
                    .filter(organization=org, current_section=section, status='active',
                            deleted_at__isnull=True)
                    .order_by('roll_number', 'first_name'))
        cards = []
        for st in students:
            card = emergency_card(st)
            card['roll'] = st.roll_number
            cards.append(card)
        fmt = (request.query_params.get('format') or 'json').lower()
        if fmt not in ('json', 'csv', 'pdf'):
            return Response({'detail': 'format must be json, csv or pdf.'}, status=400)
        audit(request, org, 'view_health', section,
              extra={'part': 'emergency_list', 'format': fmt, 'count': len(cards)})
        stamp = timezone.localdate().strftime('%Y%m%d')
        if fmt == 'csv':
            resp = HttpResponse(build_csv(cards), content_type='text/csv; charset=utf-8')
            resp['Content-Disposition'] = f'attachment; filename="emergency-list-{stamp}.csv"'
            return resp
        if fmt == 'pdf':
            from tenants.branding import get_school_name
            label = f'{section.grade.name} {section.name}'
            resp = HttpResponse(build_pdf(cards, get_school_name(org), label, request.user),
                                content_type='application/pdf')
            resp['Content-Disposition'] = f'attachment; filename="emergency-list-{stamp}.pdf"'
            return resp
        return Response({'section_id': str(section.id), 'students': cards})


class TripEmergencySummaryView(HealthBaseView):
    """GET /health/trip/<trip_id>/emergency-summary/: allergies and emergency
    contacts only, for students assigned to this trip. A driver only for a trip
    they drive/help on (scheduled or in progress); admins for any trip.

    Design choice (documented, not a bug): the school nurse is deliberately NOT allowed here. The nurse works
    from the nurse dashboard and student records; this view exists for the transport staff and administrators.
    Use can_manage_health() instead of is_school_admin() below if that ever changes."""

    def get(self, request, trip_id):
        from transport.models import StudentStopAssignment, Trip
        from transport.views import get_driver_for_user
        org = require_organization(request)
        role = get_role(request.user)
        if not (is_school_admin(request.user) or role == DRIVER):
            raise PermissionDenied('Not allowed.')
        trip = Trip.objects.select_related('route').filter(id=trip_id, route__organization=org).first()
        if trip is None:
            raise NotFound('Trip not found.')
        if role == DRIVER:
            driver = get_driver_for_user(request)
            if (driver is None or driver.id not in (trip.driver_id, trip.helper_id)
                    or trip.status not in ('scheduled', 'in_progress')):
                raise NotFound('Trip not found.')
        route_field = 'pickup_route' if trip.trip_type == 'pickup' else 'drop_route'
        student_ids = list(StudentStopAssignment.objects.filter(
            **{route_field: trip.route}, is_active=True, student__organization=org,
            student__status='active', student__deleted_at__isnull=True, academic_year__is_current=True,
        ).values_list('student_id', flat=True))
        out = []
        records = {r.student_id: r for r in StudentHealthRecord.all_objects.filter(
            organization=org, student_id__in=student_ids)}
        for st in Student.all_objects.filter(id__in=student_ids, organization=org,
                                             deleted_at__isnull=True).order_by('first_name'):
            rec = records.get(st.id)
            parents = parent_contacts(st)[:2]
            out.append({
                'student_id': str(st.id),
                'name': f'{st.first_name} {st.last_name}'.strip(),
                'allergies': [
                    {'name': a.get('name', ''), 'severity': a.get('severity', ''),
                     'reaction': a.get('reaction', '')}
                    for a in (rec.allergies if rec else []) if isinstance(a, dict)],
                'emergency_doctor_name': rec.emergency_doctor_name if rec else '',
                'emergency_doctor_phone': rec.emergency_doctor_phone if rec else '',
                'parent_contacts': [{'name': p['name'], 'phone': p['phone']} for p in parents],
            })
        audit(request, org, 'view_health', trip, extra={'part': 'trip_emergency', 'count': len(out)})
        return Response({'trip_id': str(trip.id), 'students': out})


class OverviewView(HealthBaseView):
    permission_classes = [IsAuthenticated, IsSameTenant, IsSchoolAdmin]

    def get(self, request):
        from .views_nurse import overdue_vaccination_rows
        org = require_organization(request)
        today = timezone.localdate()
        active = Student.all_objects.filter(organization=org, status='active', deleted_at__isnull=True)
        recs = StudentHealthRecord.all_objects.filter(organization=org)
        with_record = recs.filter(student__in=active).count()
        severe = sum(
            1 for allergies in recs.filter(student__in=active).exclude(allergies=[])
            .values_list('allergies', flat=True)
            if any(isinstance(a, dict) and a.get('severity') == 'severe' for a in allergies))
        return Response({
            'students_total': active.count(),
            'records_missing': active.count() - with_record,
            'unverified_parent_submissions': recs.filter(
                submitted_by_parent=True, verified_at__isnull=True).count(),
            'students_with_severe_allergies': severe,
            # same definition as the nurse dashboard: a dose due and not given (due_date < today) or a given
            # dose whose next_due_date < today with no later dose; active, not-deleted students only
            'overdue_vaccinations': len(overdue_vaccination_rows(org, today)),
        })
