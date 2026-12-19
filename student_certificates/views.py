"""
Certificate Views

API endpoints for certificate templates, requests, certificates, and verification.

Requirements (FR41-FR48):
- FR41-FR43: Generate various certificate types
- FR44-FR46: QR code verification
- FR47: Admin template configuration
- FR48: Track all certificate operations
"""

from tenants.branding import get_school_display_name
import logging

from tenants.mixins import (
    FeatureGatedViewSetMixin, TenantScopedViewSetMixin, require_organization,
    scope_by_organization,
)
from accounts.permissions import (
    IsSchoolAdminOrReadOnly, IsStaffAdminOrClerk as IsStaffOrAdmin, get_role,
    is_staff_or_admin as _is_staff_or_admin,
)


def is_staff_or_admin(user):
    """Staff, admins and office clerks (certificates are a clerk's document work)."""
    return _is_staff_or_admin(user) or get_role(user) == 'clerk'

from fees.access import linked_students
from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.views import APIView
from django.utils import timezone
from django.db import transaction
from django.db.models import Q, Count
from django.shortcuts import get_object_or_404
from django_ratelimit.decorators import ratelimit
from django.utils.decorators import method_decorator

logger = logging.getLogger(__name__)

from .models import (
    CertificateTemplate,
    CertificateRequest,
    Certificate,
    CertificateVerificationLog,
    create_certificate,
)
from .serializers import (
    CertificateTemplateListSerializer,
    CertificateTemplateDetailSerializer,
    CertificateTemplateCreateSerializer,
    CertificateRequestListSerializer,
    CertificateRequestDetailSerializer,
    CertificateRequestCreateSerializer,
    CertificateRequestApproveSerializer,
    CertificateRequestRejectSerializer,
    CertificateListSerializer,
    CertificateDetailSerializer,
    CertificateIssueSerializer,
    CertificateRevokeSerializer,
    CertificateVerifySerializer,
    CertificateVerificationResultSerializer,
    CertificateVerificationLogSerializer,
)


# ==============================================================================
# CERTIFICATE TEMPLATE VIEWS
# ==============================================================================

class CertificateTemplateViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'certificates'
    """
    FR47: Admin can configure certificate templates

    ViewSet for managing certificate templates.
    """
    queryset = CertificateTemplate.objects.all()
    permission_classes = [IsSchoolAdminOrReadOnly]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'certificate_type']
    ordering_fields = ['certificate_type', 'name', 'created_at']
    ordering = ['certificate_type']

    def get_serializer_class(self):
        if self.action == 'list':
            return CertificateTemplateListSerializer
        if self.action in ['create', 'update', 'partial_update']:
            return CertificateTemplateCreateSerializer
        return CertificateTemplateDetailSerializer

    def get_queryset(self):
        queryset = super().get_queryset()

        # Filter by active status
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        # Filter by certificate type
        cert_type = self.request.query_params.get('certificate_type')
        if cert_type:
            queryset = queryset.filter(certificate_type=cert_type)

        return queryset

    @action(detail=False, methods=['get'])
    def types(self, request):
        """Get list of certificate types"""
        return Response([
            {'value': choice[0], 'label': choice[1]}
            for choice in CertificateTemplate.CERTIFICATE_TYPES
        ])


# ==============================================================================
# CERTIFICATE REQUEST VIEWS
# ==============================================================================

class CertificateRequestViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'certificates'
    """
    FR48: Track certificate requests

    ViewSet for managing certificate requests.
    """
    queryset = CertificateRequest.objects.all()
    permission_classes = [IsAuthenticated]
    tenant_lookup = 'student__organization'
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['student__first_name', 'student__last_name', 'purpose']
    ordering_fields = ['requested_at', 'status']
    ordering = ['-requested_at']

    def get_serializer_class(self):
        if self.action == 'list':
            return CertificateRequestListSerializer
        if self.action == 'create':
            return CertificateRequestCreateSerializer
        if self.action == 'approve':
            return CertificateRequestApproveSerializer
        if self.action == 'reject':
            return CertificateRequestRejectSerializer
        return CertificateRequestDetailSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        user = self.request.user

        # Filter by status
        status_filter = self.request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        # Filter by student
        student_id = self.request.query_params.get('student')
        if student_id:
            queryset = queryset.filter(student_id=student_id)

        # Filter by template
        template_id = self.request.query_params.get('template')
        if template_id:
            queryset = queryset.filter(template_id=template_id)

        # Parents/students only see their own requests for their own children
        if not is_staff_or_admin(user):
            queryset = queryset.filter(
                requested_by=user, student__in=linked_students(user)
            )

        return queryset

    def get_permissions(self):
        if self.action in ('approve', 'reject', 'pending'):
            self.permission_classes = [IsStaffOrAdmin]
        elif self.action in ('update', 'partial_update', 'destroy'):
            # requests are changed through approve/reject only
            self.permission_classes = [IsStaffOrAdmin]
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """Approve a certificate request and optionally issue the certificate"""
        cert_request = self.get_object()

        if cert_request.requested_by_id == request.user.id:
            return Response(
                {'error': 'You cannot approve your own request'},
                status=status.HTTP_403_FORBIDDEN
            )

        if cert_request.status != 'pending':
            return Response(
                {'error': f'Cannot approve request with status: {cert_request.status}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        issue_now = request.data.get('issue_now', True)
        if isinstance(issue_now, str):
            issue_now = issue_now.lower() not in ('false', '0', 'no')

        # Approve and issue together: a failure must not leave the request
        # stuck in 'approved' without a certificate.
        with transaction.atomic():
            cert_request.approve(request.user)
            if issue_now:
                certificate = create_certificate(
                    student=cert_request.student,
                    template=cert_request.template,
                    issued_by=request.user,
                    additional_data=cert_request.additional_info
                )
                cert_request.certificate = certificate
                cert_request.status = 'issued'
                cert_request.save(update_fields=['certificate', 'status', 'updated_at'])

        return Response(CertificateRequestDetailSerializer(cert_request).data)

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        """Reject a certificate request"""
        cert_request = self.get_object()

        if cert_request.requested_by_id == request.user.id:
            return Response(
                {'error': 'You cannot reject your own request'},
                status=status.HTTP_403_FORBIDDEN
            )

        if cert_request.status != 'pending':
            return Response(
                {'error': f'Cannot reject request with status: {cert_request.status}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = CertificateRequestRejectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        cert_request.reject(request.user, serializer.validated_data.get('reason', ''))

        return Response(CertificateRequestDetailSerializer(cert_request).data)

    @action(detail=False, methods=['get'])
    def my_requests(self, request):
        """Get current user's certificate requests"""
        queryset = self.get_queryset().filter(requested_by=request.user)

        status_filter = request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        serializer = CertificateRequestListSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def pending(self, request):
        """Get all pending requests (admin only)"""
        queryset = self.get_queryset().filter(status='pending')
        serializer = CertificateRequestListSerializer(queryset, many=True)
        return Response(serializer.data)


# ==============================================================================
# CERTIFICATE VIEWS
# ==============================================================================

class CertificateViewSet(TenantScopedViewSetMixin, FeatureGatedViewSetMixin, viewsets.ModelViewSet):
    required_feature = 'certificates'
    """
    FR44-FR46: Certificate management with QR verification

    ViewSet for managing issued certificates.
    """
    queryset = Certificate.objects.all()
    permission_classes = [IsAuthenticated]
    tenant_lookup = 'student__organization'
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['certificate_number', 'student__first_name', 'student__last_name']
    ordering_fields = ['issued_date', 'certificate_number', 'created_at']
    ordering = ['-issued_date']
    http_method_names = ['get', 'post', 'head', 'options']  # No direct update/delete

    def get_permissions(self):
        if self.action in ('issue', 'revoke', 'stats', 'verification_logs'):
            self.permission_classes = [IsStaffOrAdmin]
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.action == 'list':
            return CertificateListSerializer
        if self.action == 'issue':
            return CertificateIssueSerializer
        if self.action == 'revoke':
            return CertificateRevokeSerializer
        return CertificateDetailSerializer

    def get_queryset(self):
        queryset = super().get_queryset()

        # Parents/students only see certificates of their own child / themselves
        if not is_staff_or_admin(self.request.user):
            queryset = queryset.filter(student__in=linked_students(self.request.user))

        # Filter by student
        student_id = self.request.query_params.get('student')
        if student_id:
            queryset = queryset.filter(student_id=student_id)

        # Filter by template/type
        template_id = self.request.query_params.get('template')
        if template_id:
            queryset = queryset.filter(template_id=template_id)

        cert_type = self.request.query_params.get('certificate_type')
        if cert_type:
            queryset = queryset.filter(template__certificate_type=cert_type)

        # Filter by validity
        is_valid = self.request.query_params.get('is_valid')
        if is_valid is not None:
            queryset = queryset.filter(is_valid=is_valid.lower() == 'true')

        return queryset

    @action(detail=False, methods=['post'])
    def issue(self, request):
        """
        FR41-FR43: Directly issue a certificate (admin only)

        Bypasses the request workflow for immediate issuance.
        """
        serializer = CertificateIssueSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = require_organization(request)

        from academics.models import Student

        student = get_object_or_404(
            Student.objects, id=serializer.validated_data['student_id'],
            organization=organization
        )
        template = get_object_or_404(
            CertificateTemplate.all_objects,
            id=serializer.validated_data['template_id'],
            organization=organization,
            is_active=True
        )

        certificate = create_certificate(
            student=student,
            template=template,
            issued_by=request.user,
            additional_data=serializer.validated_data.get('additional_data', {})
        )

        return Response(
            CertificateDetailSerializer(certificate).data,
            status=status.HTTP_201_CREATED
        )

    @action(detail=True, methods=['post'])
    def revoke(self, request, pk=None):
        """Revoke a certificate (staff/admin only)"""
        certificate = self.get_object()

        if not certificate.is_valid:
            return Response(
                {'error': 'Certificate is already revoked'},
                status=status.HTTP_400_BAD_REQUEST
            )

        serializer = CertificateRevokeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        certificate.revoke(request.user, serializer.validated_data['reason'])

        return Response(CertificateDetailSerializer(certificate).data)

    @action(detail=True, methods=['get'])
    def download(self, request, pk=None):
        """Download certificate PDF (generates on-the-fly if not cached)"""
        from django.http import HttpResponse
        from .pdf_generator import get_current_pdf

        certificate = self.get_object()

        # Always the school's CURRENT logo / signature authority / theme (and revoked marking);
        # the certificate content itself stays exactly as issued. Cached per branding version.
        try:
            pdf_bytes, _ = get_current_pdf(certificate, request)
        except Exception:
            logger.exception("Certificate PDF generation failed for %s", certificate.pk)
            return Response(
                {'error': 'Failed to generate PDF'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        from kaksha import pdf_watermark
        response = HttpResponse(pdf_watermark.apply(pdf_bytes, pdf_watermark.requested(request)),
                                content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{certificate.certificate_number}.pdf"'
        return response

    @action(detail=True, methods=['get'])
    def verification_logs(self, request, pk=None):
        """Get verification history for a certificate"""
        certificate = self.get_object()
        logs = certificate.verification_logs.all()[:50]
        serializer = CertificateVerificationLogSerializer(logs, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def stats(self, request):
        """Get certificate statistics (staff/admin only)"""
        today = timezone.now().date()
        certificates = self.get_queryset().order_by()
        pending = scope_by_organization(
            CertificateRequest.objects.filter(status='pending'), request, 'student__organization'
        )

        stats = {
            'total_issued': certificates.count(),
            'valid_certificates': certificates.filter(is_valid=True).count(),
            'revoked_certificates': certificates.filter(is_valid=False).count(),
            'issued_today': certificates.filter(issued_date=today).count(),
            'verified_today': certificates.filter(
                last_verified_at__date=today
            ).count(),
            'by_type': list(
                certificates.values('template__certificate_type')
                .annotate(count=Count('id'))
                .order_by('-count')
            ),
            'pending_requests': pending.count(),
        }

        return Response(stats)


# ==============================================================================
# PUBLIC VERIFICATION VIEW
# ==============================================================================

@method_decorator(ratelimit(key='ip', rate='20/m', block=True), name='dispatch')
class CertificateVerifyView(APIView):
    """
    FR45-FR46: Public certificate verification endpoint

    This endpoint is publicly accessible (no authentication required)
    to allow anyone to verify a certificate's authenticity.

    Rate Limited: 20 requests per minute per IP address to prevent abuse.
    """
    permission_classes = [AllowAny]

    def get(self, request, verification_code=None):
        """
        Verify a certificate by its verification code

        GET /certificates/verify/{verification_code}/
        """
        if not verification_code:
            # GET /certificates/verify/ (no code) used to crash with a 500.
            return Response(
                {'detail': 'A verification code is required: GET /certificates/verify/<code>/ '
                           'or POST the code to /certificates/verify/.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return self._verify_certificate(request, verification_code)

    def post(self, request, verification_code=None):
        """
        Verify a certificate by posting the verification code

        POST /api/certificates/verify/   (or /verify/<code>/, which used to crash with a 500)
        """
        if verification_code:
            return self._verify_certificate(request, verification_code)
        serializer = CertificateVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        verification_code = serializer.validated_data['verification_code']
        return self._verify_certificate(request, verification_code)

    def _verify_certificate(self, request, verification_code):
        """Internal verification logic"""
        # Get client info for logging
        ip_address = self._get_client_ip(request)
        user_agent = request.META.get('HTTP_USER_AGENT', '')[:500]

        try:
            certificate = Certificate.objects.select_related(
                'template', 'student'
            ).get(verification_code=verification_code)

            # Perform verification
            verification_result = certificate.verify()

            # Check expiry
            is_expired = False
            if certificate.valid_until:
                is_expired = certificate.valid_until < timezone.now().date()

            # Log the verification
            CertificateVerificationLog.objects.create(
                certificate=certificate,
                ip_address=ip_address,
                user_agent=user_agent,
                verified_by_user=request.user if request.user.is_authenticated else None,
                verification_result=verification_result['is_valid'] and not is_expired,
                failure_reason=(
                    'Revoked' if not certificate.is_valid
                    else 'Expired' if is_expired
                    else ''
                )
            )

            # Build response
            response_data = {
                'is_valid': verification_result['is_valid'] and not is_expired,
                'certificate_number': certificate.certificate_number,
                'certificate_type': certificate.template.certificate_type,
                'certificate_type_display': certificate.template.get_certificate_type_display(),
                'student_name': verification_result['student_name'],
                'issued_date': certificate.issued_date.isoformat(),
                'valid_until': certificate.valid_until.isoformat() if certificate.valid_until else None,
                'is_expired': is_expired,
                'is_revoked': not certificate.is_valid,
                'revocation_reason': certificate.revocation_reason if not certificate.is_valid else None,
                'school_name': get_school_display_name(getattr(certificate.student, 'organization', None)),
            }

            return Response(response_data)

        except Certificate.DoesNotExist:
            # Log failed verification attempt
            CertificateVerificationLog.objects.create(
                certificate=None,
                ip_address=ip_address,
                user_agent=user_agent,
                verification_result=False,
                failure_reason='Certificate not found'
            ) if False else None  # Don't log for non-existent certs to avoid spam

            return Response(
                {
                    'is_valid': False,
                    'error': 'Certificate not found',
                    'message': 'No certificate exists with the provided verification code.'
                },
                status=status.HTTP_404_NOT_FOUND
            )

    def _get_client_ip(self, request):
        """Get client IP address from request"""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0].strip()
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip
