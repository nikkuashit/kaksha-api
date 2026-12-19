import csv
import io

from django.http import HttpResponse
from django.utils.decorators import method_decorator
from django.db import transaction
from django_ratelimit.decorators import ratelimit
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from academics.models import AcademicYear, Student
from accounts.permissions import SCHOOL_STAFF, IsSchoolAdmin, IsStaffOrAdmin, get_role
from kaksha.csv_safe import safe_cell
from conduct.access import teacher_section_ids
from health.access import teaches_section
from tenants.audit import record_audit
from tenants.branding import get_school_name
from tenants.mixins import (
    FeatureGatedViewSetMixin, TenantScopedViewSetMixin, ensure_same_organization, require_organization,
    scope_by_organization,
)
from tenants.models import Organization
from tenants.permissions import IsSameTenant

from . import certificates as certs
from . import udise
from .models import CertificateSeries, CoScholasticGrade, IssuedCertificate, StudentStatutoryProfile
from .serializers import (
    CancelSerializer, CoScholasticBulkSerializer, CoScholasticGradeSerializer, IssueCertificateSerializer,
    IssuedCertificateSerializer, SeriesSerializer, StatutoryProfileSerializer,
)


def _student_or_404(request, student_id):
    student = scope_by_organization(Student.all_objects.filter(deleted_at__isnull=True), request).filter(
        id=student_id).first()
    if student is None:
        raise ValidationError({'student': 'Student not found.'})
    return student


# --------------------------------------------------------------------------- UDISE+
class UdiseViewSet(viewsets.ViewSet):
    """UDISE+-style enrolment export (not an official upload file)."""
    permission_classes = [IsSchoolAdmin, IsSameTenant]

    @action(detail=False, methods=['get'])
    def validate(self, request):
        org = require_organization(request)
        return Response(udise.validation_report(
            org, request.query_params.get('section'), request.query_params.get('grade')))

    @action(detail=False, methods=['get'])
    def export(self, request):
        org = require_organization(request)
        rows = udise.build_rows(org, request.query_params.get('section'), request.query_params.get('grade'))
        if request.query_params.get('only_complete') in ('1', 'true', 'True'):
            rows = [r for r in rows if not r[2]]
        fmt = request.query_params.get('file_format', 'xlsx')
        if fmt not in ('csv', 'xlsx'):
            raise ValidationError({'file_format': 'Use csv or xlsx.'})
        record_audit(request, org, 'udise_export', org, extra={'rows': len(rows), 'format': fmt})
        if fmt == 'csv':
            resp = HttpResponse(udise.export_csv(rows), content_type='text/csv; charset=utf-8')
            resp['Content-Disposition'] = 'attachment; filename="udise_style_enrolment.csv"'
        else:
            resp = HttpResponse(
                udise.export_xlsx(rows, get_school_name(org)),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            resp['Content-Disposition'] = 'attachment; filename="udise_style_enrolment.xlsx"'
        resp['X-Export-Notice'] = udise.EXPORT_NOTICE
        return resp


class StudentProfileViewSet(viewsets.ViewSet):
    """GET/PUT /compliance/student-profiles/<student_id>/ - statutory (UDISE+) fields of one student."""
    permission_classes = [IsSchoolAdmin, IsSameTenant]

    def retrieve(self, request, pk=None):
        student = _student_or_404(request, pk)
        prof = StudentStatutoryProfile.all_objects.filter(student=student).first()
        return Response(StatutoryProfileSerializer(prof).data if prof else StatutoryProfileSerializer(
            StudentStatutoryProfile(student=student)).data)

    def update(self, request, pk=None, partial=False):
        org = require_organization(request)
        student = _student_or_404(request, pk)
        prof = StudentStatutoryProfile.all_objects.filter(student=student).first() or StudentStatutoryProfile(
            student=student, organization=org)
        ser = StatutoryProfileSerializer(prof, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        # prof.pk is a UUID default, always set: an unsaved profile is detected through _state.adding
        before = None if prof._state.adding else StatutoryProfileSerializer(prof).data
        ser.save()
        record_audit(request, org, 'statutory_profile_update', student, before=before, after=ser.data)
        return Response(ser.data)

    partial_update = update


# --------------------------------------------------------------------------- co-scholastic
class CoScholasticViewSet(TenantScopedViewSetMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = CoScholasticGrade.all_objects.all()
    serializer_class = CoScholasticGradeSerializer
    permission_classes = [IsStaffOrAdmin]
    pagination_class = None

    def get_queryset(self):
        qs = super().get_queryset().filter(student__deleted_at__isnull=True)
        if get_role(self.request.user) == SCHOOL_STAFF:  # teachers: only the sections they teach
            qs = qs.filter(student__current_section_id__in=teacher_section_ids(self.request.user))
        for param in ('student', 'academic_year', 'term'):
            value = self.request.query_params.get(param)
            if value:
                qs = qs.filter(**{param: value})
        return qs

    @action(detail=False, methods=['post'])
    def bulk(self, request):
        """Upsert a student's co-scholastic grades for one term."""
        org = require_organization(request)
        ser = CoScholasticBulkSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        student = _student_or_404(request, d['student'])
        if get_role(request.user) == SCHOOL_STAFF and not teaches_section(request.user, student.current_section):
            raise PermissionDenied('You can only grade students of the sections you teach.')
        year = AcademicYear.all_objects.filter(id=d['academic_year']).first()
        if year is None or year.organization_id != org.id:
            raise ValidationError({'academic_year': 'Academic year not found.'})
        with transaction.atomic():
            for e in d['entries']:
                CoScholasticGrade.all_objects.update_or_create(
                    student=student, academic_year=year, term=d['term'], area=e['area'],
                    defaults={'grade': e['grade'], 'remarks': e['remarks'], 'organization': org})
        qs = CoScholasticGrade.all_objects.filter(student=student, academic_year=year, term=d['term'])
        return Response(CoScholasticGradeSerializer(qs, many=True).data)


# --------------------------------------------------------------------------- TC / CC register
class CertificateRegisterViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin,
                                 mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                                 viewsets.GenericViewSet):
    """No update or delete: register entries are immutable (cancel + reissue as duplicate)."""
    required_feature = 'certificates'
    queryset = IssuedCertificate.all_objects.select_related('student', 'academic_year')
    serializer_class = IssuedCertificateSerializer
    permission_classes = [IsSchoolAdmin]
    search_fields = ['number', 'student__first_name', 'student__last_name', 'student__admission_number']

    def get_queryset(self):
        qs = super().get_queryset()
        p = self.request.query_params
        for param, field in (('cert_type', 'cert_type'), ('status', 'status'), ('academic_year', 'academic_year_id'),
                             ('student', 'student_id')):
            if p.get(param):
                qs = qs.filter(**{field: p[param]})
        return qs.order_by('-created_at')

    def create(self, request, *args, **kwargs):
        org = require_organization(request)
        ser = IssueCertificateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        student = _student_or_404(request, d['student'])
        try:
            cert = certs.issue_certificate(
                request, org, cert_type=d['cert_type'], student=student, issue_date=d.get('issue_date'),
                reason=d['reason'], last_class=d['last_class'], conduct=d['conduct'], remarks=d['remarks'],
                acknowledge_dues=d['acknowledge_dues'], duplicate_of=d['duplicate_of'],
                academic_year=d.get('academic_year'))
        except certs.FeeDuesError as exc:
            return Response({'code': 'fee_dues', 'dues': f'{exc.amount:.2f}',
                             'detail': 'Student has unpaid fees. Resend with acknowledge_dues=true to issue anyway.'},
                            status=status.HTTP_409_CONFLICT)
        return Response(IssuedCertificateSerializer(cert).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='dues-check')
    def dues_check(self, request):
        student = _student_or_404(request, request.query_params.get('student'))
        amount = certs.fee_dues(student)
        return Response({'student': str(student.id), 'dues': f'{amount:.2f}', 'has_dues': amount > 0})

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        cert = self.get_object()
        ser = CancelSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        certs.cancel_certificate(request, cert, ser.validated_data['reason'])
        data = IssuedCertificateSerializer(cert).data
        if getattr(cert, 'transfer_warning', ''):
            data['warning'] = cert.transfer_warning
        return Response(data)

    @action(detail=True, methods=['get'])
    def pdf(self, request, pk=None):
        cert = self.get_object()
        from kaksha import pdf_watermark
        if pdf_watermark.requested(request):
            return Response({'detail': 'An issued certificate cannot be marked as a draft.'}, status=status.HTTP_400_BAD_REQUEST)
        record_audit(request, cert.organization, f'{cert.cert_type}_download', cert)
        resp = HttpResponse(certs.render_pdf(request, cert), content_type='application/pdf')
        resp['Content-Disposition'] = f'attachment; filename="{cert.number}.pdf"'
        return resp

    @action(detail=False, methods=['get'])
    def export(self, request):
        rows = self.filter_queryset(self.get_queryset())
        headers = ['Register No', 'Type', 'Issue Date', 'Student', 'Admission No', 'Class', 'Reason', 'Conduct',
                   'Duplicate', 'Fee Dues', 'Status', 'Cancel Reason']
        data = [[c.number, c.cert_type.upper(), c.issue_date.isoformat(), c.student.full_name,
                 c.student.admission_number, c.last_class, c.reason, c.conduct, 'Y' if c.is_duplicate else 'N',
                 str(c.dues_amount), c.status, c.cancel_reason] for c in rows]
        data = [[safe_cell(v) for v in r] for r in data]
        if request.query_params.get('file_format', 'csv') == 'xlsx':
            from openpyxl import Workbook
            wb = Workbook()
            wb.active.append(headers)
            for r in data:
                wb.active.append(r)
            out = io.BytesIO()
            wb.save(out)
            resp = HttpResponse(out.getvalue(),
                                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            resp['Content-Disposition'] = 'attachment; filename="tc_cc_register.xlsx"'
            return resp
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(headers)
        w.writerows(data)
        resp = HttpResponse(buf.getvalue().encode('utf-8-sig'), content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = 'attachment; filename="tc_cc_register.csv"'
        return resp

    @action(detail=False, methods=['get', 'put'])
    def series(self, request):
        """GET: the numbering series for a year. PUT {cert_type, academic_year, prefix}: change the prefix
        (only before the first number of that series has been issued)."""
        org = require_organization(request)
        year = certs.resolve_year(org, request.query_params.get('academic_year') or request.data.get('academic_year'))
        if request.method == 'GET':
            out = []
            for t in ('tc', 'cc'):
                s = CertificateSeries.all_objects.filter(organization=org, cert_type=t, academic_year=year).first()
                out.append({'cert_type': t, 'academic_year': str(year.id), 'academic_year_name': year.name,
                            'prefix': s.prefix if s else CertificateSeries.DEFAULT_PREFIX[t],
                            'last_number': s.last_number if s else 0})
            return Response(out)
        cert_type = request.data.get('cert_type')
        if cert_type not in ('tc', 'cc'):
            raise ValidationError({'cert_type': 'Use tc or cc.'})
        prefix = certs.clean_prefix(request.data.get('prefix'))
        with transaction.atomic():
            s = certs.get_series(org, cert_type, year, lock=True)
            if s.last_number > 0:
                raise ValidationError({'prefix': 'Numbers were already issued in this series; the prefix is locked.'})
            s.prefix = prefix
            s.save(update_fields=['prefix'])
        record_audit(request, org, 'cert_series_prefix', s, after={'prefix': prefix})
        return Response(SeriesSerializer(s).data)


# --------------------------------------------------------------------------- public verification
@method_decorator(ratelimit(key='ip', rate='30/m', block=False), name='dispatch')
class RegisterVerifyView(APIView):
    """GET /compliance/verify/?org=<school-slug>&number=<register-number> - public, minimal fields."""
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        if getattr(request._request, 'limited', False):  # set by django-ratelimit; answer 429, not 403
            resp = Response({'detail': 'Too many requests. Please try again in a minute.'},
                            status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp['Retry-After'] = '60'
            return resp
        slug = (request.query_params.get('org') or '').strip()
        number = (request.query_params.get('number') or '').strip()
        cert = None
        if slug and number:
            org = Organization.objects.filter(slug=slug).first()
            if org is not None:
                cert = IssuedCertificate.all_objects.filter(organization=org, number=number).select_related(
                    'student', 'organization').first()
        if cert is None:
            return Response({'valid': False, 'detail': 'No such certificate.'}, status=status.HTTP_404_NOT_FOUND)
        first = cert.student.first_name
        last = cert.student.last_name
        masked = f'{first} {last[:1]}.' if last else first
        return Response({
            'valid': cert.status == 'issued',
            'status': cert.status,
            'cert_type': cert.cert_type,
            'number': cert.number,
            'school_name': get_school_name(cert.organization),
            'student_name': masked,
            'issue_date': cert.issue_date.isoformat(),
            'is_duplicate': cert.is_duplicate,
        })
