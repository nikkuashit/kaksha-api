"""Nurse module: screenings, immunisation/visit updates, student lookup and the
nurse to-do dashboard. Restricted to school admin and nurse ('full' access level);
a parent only ever reads their own child's immunisations (health/views.py)."""
import datetime

from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.permissions import IsSchoolAdminOrNurse
from academics.models import Student
from tenants.mixins import require_organization
from tenants.permissions import IsSameTenant

from . import serializers_nurse as nser
from .audit import audit
from .models import HealthScreening, SickBayVisit, VaccinationRecord
from .serializers import VaccinationSerializer
from .views import HealthBaseView, _authorised_student, _is_uuid


class NurseBaseView(HealthBaseView):
    permission_classes = [IsAuthenticated, IsSameTenant, IsSchoolAdminOrNurse]


def _name(st):
    return f'{st.first_name} {st.last_name}'.strip()


def _class_label(st):
    sec = st.current_section
    return f'{sec.grade.name} {sec.name}' if sec else ''


class ScreeningView(NurseBaseView):
    """GET/POST /health/students/<id>/screenings/ ; DELETE ?id=<screening id>"""

    def get(self, request, student_id):
        student, _ = _authorised_student(request, student_id, ('full',))
        rows = HealthScreening.all_objects.filter(student=student, organization=request.organization)
        audit(request, request.organization, 'view_health', student, extra={'part': 'screenings'})
        return Response(nser.HealthScreeningSerializer(rows, many=True).data)

    def post(self, request, student_id):
        student, _ = _authorised_student(request, student_id, ('full',))
        s = nser.HealthScreeningSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        row = s.save(student=student, organization=request.organization, recorded_by=request.user)
        audit(request, request.organization, 'update', row,
              extra={'kind': 'screening_create', 'student_id': str(student.id)})
        return Response(nser.HealthScreeningSerializer(row).data, status=status.HTTP_201_CREATED)

    def delete(self, request, student_id):
        student, _ = _authorised_student(request, student_id, ('full',))
        sid = request.query_params.get('id')
        row = (HealthScreening.all_objects.filter(
            student=student, organization=request.organization, id=sid).first()
            if _is_uuid(sid) else None)
        if row is None:
            raise NotFound('Screening not found.')
        audit(request, request.organization, 'update', row,
              extra={'kind': 'screening_delete', 'student_id': str(student.id)})
        row.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class VaccinationItemView(NurseBaseView):
    """PATCH /health/students/<id>/vaccinations/<vid>/ : e.g. record the date given
    or set the next due date."""

    def patch(self, request, student_id, vaccination_id):
        student, _ = _authorised_student(request, student_id, ('full',))
        row = VaccinationRecord.all_objects.filter(
            student=student, organization=request.organization, id=vaccination_id).first()
        if row is None:
            raise NotFound('Vaccination not found.')
        s = VaccinationSerializer(row, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        audit(request, request.organization, 'update', row,
              extra={'kind': 'vaccination_update', 'fields': sorted(s.validated_data.keys()),
                     'student_id': str(student.id)})
        return Response(VaccinationSerializer(row).data)


class SickBayItemView(NurseBaseView):
    """PATCH /health/students/<id>/sickbay/<vid>/ : mark the parent as informed,
    add the action taken."""

    def patch(self, request, student_id, visit_id):
        student, _ = _authorised_student(request, student_id, ('full',))
        row = SickBayVisit.all_objects.filter(
            student=student, organization=request.organization, id=visit_id).first()
        if row is None:
            raise NotFound('Visit not found.')
        s = nser.VisitUpdateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        for k, v in s.validated_data.items():
            setattr(row, k, v)
        row.save()
        audit(request, request.organization, 'update', row,
              extra={'kind': 'sickbay_update', 'fields': sorted(s.validated_data.keys()),
                     'student_id': str(student.id)})
        return Response(nser.SickBayVisitSerializer(row).data)


class StudentLookupView(NurseBaseView):
    """GET /health/students/?search= : minimal directory so a nurse can open a
    student's health page (id, name, admission no, class only; no other data)."""

    def get(self, request):
        org = require_organization(request)
        qs = Student.objects.select_related('current_section__grade').filter(
            organization=org, status='active')
        term = (request.query_params.get('search') or '').strip()
        if term:
            qs = qs.filter(Q(first_name__icontains=term) | Q(last_name__icontains=term)
                           | Q(admission_number__icontains=term))
        out = [{'id': str(st.id), 'name': _name(st), 'admission_number': st.admission_number,
                'class': _class_label(st)} for st in qs.order_by('first_name', 'last_name')[:25]]
        return Response({'results': out})


def overdue_vaccination_rows(org, today=None):
    """Immunisations the nurse must chase: a dose that is due but not given, or a
    given dose whose next dose date has passed with no later dose recorded."""
    today = today or timezone.localdate()
    rows = (VaccinationRecord.all_objects.select_related('student__current_section__grade')
            .filter(organization=org, student__status='active', student__deleted_at__isnull=True)
            .filter(Q(date_given__isnull=True, due_date__lt=today)
                    | Q(date_given__isnull=False, next_due_date__lt=today)))
    out = []
    for r in rows:
        if r.date_given is not None:
            later = VaccinationRecord.all_objects.filter(
                organization=org, student=r.student, vaccine_name__iexact=r.vaccine_name,
                dose_number__gt=r.dose_number).exists()
            if later:
                continue
            due, dose = r.next_due_date, r.dose_number + 1
        else:
            due, dose = r.due_date, r.dose_number
        out.append({
            'id': str(r.id), 'student_id': str(r.student_id), 'student_name': _name(r.student),
            'class': _class_label(r.student), 'vaccine_name': r.vaccine_name, 'dose_number': dose,
            'due_date': due, 'days_overdue': (today - due).days,
        })
    out.sort(key=lambda x: -x['days_overdue'])
    return out


class NurseDashboardView(NurseBaseView):
    """GET /health/nurse/dashboard/ : the nurse to-do list."""

    def get(self, request):
        org = require_organization(request)
        today = timezone.localdate()
        overdue = overdue_vaccination_rows(org, today)
        visits = (SickBayVisit.all_objects.select_related('student__current_section__grade')
                  .filter(organization=org, student__deleted_at__isnull=True))
        recent_qs = visits.filter(visited_at__gte=timezone.now() - datetime.timedelta(days=14))
        recent = list(recent_qs[:15])
        # filter BEFORE slicing, so an uninformed visit is not hidden behind 30 informed ones
        not_informed = list(recent_qs.filter(parent_informed=False)[:30])

        def vrow(v):
            return {'id': str(v.id), 'student_id': str(v.student_id), 'student_name': _name(v.student),
                    'class': _class_label(v.student), 'visited_at': v.visited_at,
                    'complaint': v.complaint, 'action_taken': v.action_taken,
                    'parent_informed': v.parent_informed}
        upcoming_end = today + datetime.timedelta(days=30)
        upcoming = VaccinationRecord.all_objects.filter(
            organization=org, student__status='active', student__deleted_at__isnull=True,
            date_given__isnull=True,
            due_date__gte=today, due_date__lte=upcoming_end).count()
        audit(request, org, 'view_health', request.user, extra={'part': 'nurse_dashboard'})
        return Response({
            'overdue_immunisations': overdue,
            'overdue_count': len(overdue),
            'upcoming_immunisations_30d': upcoming,
            'visits_today': visits.filter(visited_at__date=today).count(),
            'visits_parent_not_informed': [vrow(v) for v in not_informed],
            'recent_visits': [vrow(v) for v in recent],
        })
